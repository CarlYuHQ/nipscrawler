#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse
import asyncio
import json
import logging
import os
from collections import OrderedDict
from urllib.parse import urlparse, parse_qs

import lxml.html as html
from playwright.async_api import async_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OPEN_REVIEW_BASE = "https://openreview.net"

parser = argparse.ArgumentParser()
parser.add_argument("--output-dir", default=BASE_DIR, help="输出目录")
parser.add_argument("--venue-prefix", default="NeurIPS", help="会议前缀，如 NeurIPS")
parser.add_argument("--years", default="2022,2023,2024,2025", help="年份列表，如 2022,2023,2024,2025")
parser.add_argument("--tab-keywords", default="oral,spotlight,poster,reject,withdrawn,submitted,desk", help="tab 关键词白名单，逗号分隔")
parser.add_argument("--tabs", default="", help="固定 tab 列表（逗号分隔），如 tab-accept-oral,tab-accept-spotlight")
parser.add_argument("--max-pages", type=int, default=0, help="每个 tab 最多抓取页数（0表示不限制，默认全量）")
parser.add_argument("--page-timeout", type=int, default=60, help="页面等待超时（秒）")
parser.add_argument("--headless", action="store_false", default=True, help="是否无头模式")
parser.add_argument("--disable-resume", action="store_true", help="禁用断点续跑")
args = parser.parse_args()

logger = logging.getLogger(__file__)
logger.setLevel(logging.DEBUG)
formatter = logging.Formatter("%(asctime)s %(levelname)s [%(filename)s:%(lineno)d] %(message)s")
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(formatter)
fh = logging.FileHandler(f"{__file__}.log", encoding="utf-8")
fh.setLevel(logging.INFO)
fh.setFormatter(formatter)
logger.addHandler(ch)
logger.addHandler(fh)


def parse_years(years_text):
    years = []
    for item in years_text.split(","):
        item = item.strip()
        if item.isdigit():
            years.append(item)
    return years


def parse_tab_keywords(text):
    return [x.strip().lower() for x in text.split(",") if x.strip()]


def parse_tabs(text):
    return [x.strip() for x in text.split(",") if x.strip()]


def collect_tab_candidates_from_html(content):
    dom = html.fromstring(content)
    candidates = OrderedDict()

    for href in dom.xpath('//a[starts-with(@href, "#")]/@href'):
        tab = href.lstrip("#").strip()
        if tab:
            candidates[tab] = True

    for div_id in dom.xpath("//div[@id]/@id"):
        val = div_id.strip()
        if not val:
            continue
        if any(k in val.lower() for k in ["accept", "reject", "spotlight", "poster", "oral", "submitted", "withdrawn"]):
            candidates[val] = True

    return list(candidates.keys())


def resolve_fixed_tabs(requested_tabs, available_tabs):
    """
    将用户传入的 tab 映射为当前页面真实容器 id。
    兼容 2022 年命名差异：accepted-papers / rejected-papers-opted-in-public。
    """
    avail_set = set(available_tabs)
    resolved = []

    for raw_tab in requested_tabs:
        tab = raw_tab.lstrip("#").strip()
        tab_no_prefix = tab.replace("tab-", "", 1)
        mapped = None

        if tab in avail_set:
            mapped = tab
        elif tab_no_prefix in avail_set:
            mapped = tab_no_prefix
        else:
            low = tab_no_prefix.lower()
            if low in {"accept-oral", "accept-spotlight", "accept-poster"} and "accepted-papers" in avail_set:
                mapped = "accepted-papers"
            elif low == "reject" and "rejected-papers-opted-in-public" in avail_set:
                mapped = "rejected-papers-opted-in-public"
            else:
                if low == "accept-oral":
                    mapped = next((x for x in available_tabs if "accept" in x.lower() and "oral" in x.lower()), None)
                elif low == "accept-spotlight":
                    mapped = next((x for x in available_tabs if "accept" in x.lower() and "spotlight" in x.lower()), None)
                elif low == "accept-poster":
                    mapped = next((x for x in available_tabs if "accept" in x.lower() and "poster" in x.lower()), None)
                elif low == "reject":
                    mapped = next((x for x in available_tabs if "reject" in x.lower()), None)

        if mapped:
            resolved.append(mapped)
        else:
            logger.warning(f"请求的 tab `{raw_tab}` 在当前页面未匹配到容器，已跳过")

    return list(dict.fromkeys(resolved))


async def wait_and_collect_tabs(page, timeout_ms=20000):
    """轮询等待前端把tab容器渲染出来。"""
    deadline = asyncio.get_event_loop().time() + (timeout_ms / 1000.0)
    last = []
    while asyncio.get_event_loop().time() < deadline:
        content = await page.content()
        last = collect_tab_candidates_from_html(content)
        if last:
            return last
        await asyncio.sleep(1)
    return last


async def ensure_tab_activated(page, tab_id):
    """尝试点击tab导航，确保目标tab处于激活态。"""
    candidates = candidate_container_ids(tab_id)
    for cid in candidates:
        for sel in (f'a[href="#{cid}"]', f'a[href*="#{cid}"]'):
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click()
                    await asyncio.sleep(1.2)
                    return True
            except Exception:
                continue
    return False


def candidate_container_ids(tab_id):
    candidates = [tab_id]
    tab_without_prefix = tab_id.replace("tab-", "", 1)
    if tab_without_prefix != tab_id:
        candidates.append(tab_without_prefix)
    return list(dict.fromkeys(candidates))


def extract_forum_id(url):
    if not url:
        return ""
    if url.startswith("/"):
        url = f"{OPEN_REVIEW_BASE}{url}"
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    if "id" in query and query["id"]:
        return query["id"][0]
    if "/forum?id=" in url:
        return url.split("/forum?id=")[-1]
    return ""


def load_existing_forum_ids(list_path):
    seen = set()
    if not os.path.exists(list_path):
        return seen
    with open(list_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                if isinstance(data, list) and len(data) >= 2:
                    links = data[1]
                    if isinstance(links, list):
                        for link in links:
                            forum_id = extract_forum_id(link)
                            if forum_id:
                                seen.add(forum_id)
            except json.JSONDecodeError:
                continue
    return seen


def load_checkpoint(checkpoint_path):
    if not os.path.exists(checkpoint_path):
        return 1
    try:
        with open(checkpoint_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        return int(payload.get("last_page", 0)) + 1
    except Exception:
        return 1


def save_checkpoint(checkpoint_path, page_num):
    payload = {"last_page": page_num}
    with open(checkpoint_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def extract_items_from_content(html_content, tab_id):
    dom = html.fromstring(html_content)
    container_ids = candidate_container_ids(tab_id)
    title_xpath = ".//h4/a/text()"
    url_xpath = ".//h4/a/@href"
    author_xpath = './div[@class="note-authors"]/a'

    matched_items = []
    for container_id in container_ids:
        item_xpath = f'//div[@id="{container_id}"]//li'
        items = dom.xpath(item_xpath)
        if len(items) > len(matched_items):
            matched_items = items

    if not matched_items:
        matched_items = dom.xpath('//li[.//h4/a[contains(@href, "/forum?id=")]]')

    results = []
    for item in matched_items:
        title = "".join(item.xpath(title_xpath)).strip()
        if not title:
            continue
        urls = [u.strip() for u in item.xpath(url_xpath) if u.strip()]
        authors = []
        for author in item.xpath(author_xpath):
            name = "-".join(author.xpath("./text()"))
            email = "-".join(author.xpath("./@title"))
            authors.append((name, email))
        results.append((title, urls, authors))
    return results


async def discover_tabs(page, group_url, tab_keywords, timeout_ms):
    await page.goto(group_url, wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
    except Exception:
        logger.warning("tab 发现阶段 networkidle 超时，继续按当前页面内容解析")
    await asyncio.sleep(2)
    content = await page.content()
    candidates = OrderedDict((x, True) for x in collect_tab_candidates_from_html(content))

    filtered = []
    for tab in candidates.keys():
        tab_lower = tab.lower()
        if any(k in tab_lower for k in tab_keywords):
            filtered.append(tab)

    return list(dict.fromkeys(filtered))


async def is_last_page(page, tab_id):
    for container_id in candidate_container_ids(tab_id):
        # 只检查“单步下一页(›)”是否被禁用，避免把“跳尾页(»)”误判为翻页控制
        disabled_xpath = (
            f'//div[@id="{container_id}"]//ul[contains(@class, "pagination")]'
            f'//li[contains(@class, "right-arrow") and contains(@class, "disabled")]'
            f'[.//span[normalize-space(text())="›"]]'
        )
        disabled = await page.query_selector(disabled_xpath)
        if disabled:
            return True
    return False


async def goto_next_page(page, tab_id):
    async def get_active_page_num(container_id):
        active_xpath = (
            f'//div[@id="{container_id}"]//ul[contains(@class, "pagination")]'
            f'//li[contains(@class, "active")]/a'
        )
        active_el = await page.query_selector(active_xpath)
        if not active_el:
            return None
        try:
            txt = (await active_el.inner_text()).strip()
            return int(txt) if txt.isdigit() else None
        except Exception:
            return None

    for container_id in candidate_container_ids(tab_id):
        prev_active = await get_active_page_num(container_id)

        # 优先点击“当前激活页”的下一个页码按钮，避免误点到跳尾页
        next_numeric_xpath = (
            f'//div[@id="{container_id}"]//ul[contains(@class, "pagination")]'
            f'//li[contains(@class, "active")]/following-sibling::li['
            f'not(contains(@class, "right-arrow")) and not(contains(@class, "left-arrow"))][1]/a'
        )
        next_buttons = await page.query_selector_all(next_numeric_xpath)

        # 回退到“单步下一页(›)”
        next_xpath = (
            f'//div[@id="{container_id}"]//ul[contains(@class, "pagination")]'
            f'//li[contains(@class, "right-arrow") and not(contains(@class, "disabled"))]'
            f'[.//span[normalize-space(text())="›"]]/a'
        )
        if not next_buttons:
            next_buttons = await page.query_selector_all(next_xpath)
        if not next_buttons:
            continue
        for next_button in next_buttons:
            try:
                if not await next_button.is_visible():
                    continue
                await next_button.click()
                await page.wait_for_load_state("domcontentloaded")
                try:
                    await page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:
                    logger.debug(f"{tab_id} 翻页后 networkidle 超时，继续处理")
                await asyncio.sleep(1.5)
                curr_active = await get_active_page_num(container_id)
                if prev_active is None or curr_active is None or curr_active != prev_active:
                    return True
                logger.warning(f"{tab_id} 翻页后页码未变化（{prev_active}），尝试其他翻页按钮")
            except Exception:
                continue

        await asyncio.sleep(1.2)
        retry_buttons = await page.query_selector_all(next_numeric_xpath)
        if not retry_buttons:
            retry_buttons = await page.query_selector_all(next_xpath)
        for next_button in retry_buttons:
            try:
                await next_button.click(timeout=2000)
                await page.wait_for_load_state("domcontentloaded")
                return True
            except Exception:
                continue
    return False


async def retry_next_page_after_reload(page, tab_id):
    """在第一页无法翻页时进行一次保守重试，避免前端延迟导致误判。"""
    try:
        await page.reload(wait_until="domcontentloaded")
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        await asyncio.sleep(2)
        return await goto_next_page(page, tab_id)
    except Exception:
        return False


async def jump_to_page(page, tab_id, start_page):
    if start_page <= 1:
        return
    current = 1
    while current < start_page:
        if await is_last_page(page, tab_id):
            break
        try:
            moved = await goto_next_page(page, tab_id)
        except Exception:
            break
        if not moved:
            break
        current += 1


async def crawl_single_tab(page, conference_name, tab_id, group_url, timeout_ms):
    tab_dir = os.path.join(args.output_dir, f"{conference_name}-{tab_id}")
    os.makedirs(tab_dir, exist_ok=True)

    list_path = os.path.join(tab_dir, "list.txt")
    checkpoint_path = os.path.join(tab_dir, "checkpoint.json")
    seen_forum_ids = load_existing_forum_ids(list_path)
    resume_enabled = not args.disable_resume
    start_page = load_checkpoint(checkpoint_path) if resume_enabled else 1

    logger.info(f"开始抓取 {conference_name}-{tab_id}，起始页: {start_page}")
    real_url = f"{group_url}#{tab_id}"
    await page.goto(real_url, wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
    except Exception:
        logger.warning(f"{conference_name}-{tab_id} 首屏 networkidle 超时，继续抓取")
    await asyncio.sleep(2)
    await ensure_tab_activated(page, tab_id)

    if start_page > 1:
        if args.max_pages > 0 and start_page > args.max_pages:
            logger.info(f"{conference_name}-{tab_id} checkpoint 起始页 {start_page} 超过 max-pages={args.max_pages}，跳过")
            return {
                "pages_processed": 0,
                "failed_pages": 0,
                "newly_added": 0,
                "duplicated": 0,
            }
        logger.info(f"{conference_name}-{tab_id} 跳转到第 {start_page} 页")
        await jump_to_page(page, tab_id, start_page)

    page_num = start_page
    failed_pages = 0
    newly_added = 0
    duplicated = 0
    empty_streak = 0
    processed_pages = 0

    while True:
        if args.max_pages > 0 and page_num > args.max_pages:
            logger.info(f"{conference_name}-{tab_id} 达到 max-pages={args.max_pages}，停止该 tab")
            break
        try:
            content = await page.content()
            with open(os.path.join(tab_dir, f"index-{page_num}.html"), "w", encoding="utf-8") as f:
                f.write(content)

            extracted_items = extract_items_from_content(content, tab_id)
            if not extracted_items:
                empty_streak += 1
                logger.warning(f"{conference_name}-{tab_id} 第 {page_num} 页未解析到论文，连续空页: {empty_streak}")
                if empty_streak >= 2:
                    logger.warning(f"{conference_name}-{tab_id} 连续空页达到阈值，停止该 tab")
                    break
            else:
                empty_streak = 0

            current_page_ids = []
            with open(list_path, "a", encoding="utf-8") as out_f:
                for item in extracted_items:
                    urls = item[1] if len(item) > 1 else []
                    forum_id = ""
                    for link in urls:
                        forum_id = extract_forum_id(link)
                        if forum_id:
                            break
                    if forum_id:
                        current_page_ids.append(forum_id)
                    if forum_id and forum_id in seen_forum_ids:
                        duplicated += 1
                        continue
                    if forum_id:
                        seen_forum_ids.add(forum_id)
                    out_f.write(json.dumps(item, ensure_ascii=False) + "\n")
                    newly_added += 1

            save_checkpoint(checkpoint_path, page_num)
            processed_pages += 1
            logger.info(
                f"{conference_name}-{tab_id} 第 {page_num} 页完成，新增 {newly_added}，去重 {duplicated}"
            )

            # 页面内容重复时不立即终止，由“是否最后一页”和“是否能翻页”来控制退出，
            # 避免偶发渲染延迟导致的误停。
        except Exception as e:
            failed_pages += 1
            logger.exception(f"{conference_name}-{tab_id} 第 {page_num} 页处理失败: {e}")
            await asyncio.sleep(2)

        if await is_last_page(page, tab_id):
            logger.info(f"{conference_name}-{tab_id} 已到最后一页: {page_num}")
            break

        try:
            moved = await goto_next_page(page, tab_id)
        except Exception as e:
            failed_pages += 1
            logger.exception(f"{conference_name}-{tab_id} 翻页失败，停止该 tab: {e}")
            break

        if not moved:
            if page_num == 1:
                logger.warning(f"{conference_name}-{tab_id} 第1页未找到下一页按钮，尝试reload后重试一次")
                moved = await retry_next_page_after_reload(page, tab_id)
                if moved:
                    page_num += 1
                    continue
            logger.info(f"{conference_name}-{tab_id} 未找到下一页按钮，停止于第 {page_num} 页")
            break
        page_num += 1

    return {
        "pages_processed": processed_pages,
        "failed_pages": failed_pages,
        "newly_added": newly_added,
        "duplicated": duplicated,
    }


async def main1():
    years = parse_years(args.years)
    tab_keywords = parse_tab_keywords(args.tab_keywords)
    fixed_tabs = parse_tabs(args.tabs)
    timeout_ms = args.page_timeout * 1000
    summary = {}

    if not years:
        logger.error("未提供有效年份，请检查 --years 参数")
        return 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=args.headless)
        page = await browser.new_page()

        for year in years:
            conference_name = f"{args.venue_prefix}{year}"
            group_url = f"{OPEN_REVIEW_BASE}/group?id={args.venue_prefix}.cc/{year}/Conference"
            logger.info(f"开始发现 tab: {conference_name} ({group_url})")

            try:
                if fixed_tabs:
                    # 固定 tab 模式也先按真实页面容器做映射，避免 2022 这类年份命名不一致
                    await page.goto(group_url, wait_until="domcontentloaded", timeout=timeout_ms)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
                    except Exception:
                        pass
                    available_tabs = await wait_and_collect_tabs(page, timeout_ms=20000)
                    tabs = resolve_fixed_tabs(fixed_tabs, available_tabs)
                    logger.info(f"{conference_name} tab映射: 请求={fixed_tabs} -> 实际={tabs}")
                else:
                    tabs = await discover_tabs(page, group_url, tab_keywords, timeout_ms)
            except Exception as e:
                logger.exception(f"{conference_name} tab 自动发现失败: {e}")
                continue

            if not tabs:
                logger.warning(f"{conference_name} 未发现符合关键词的 tab，跳过该年份")
                continue

            summary[conference_name] = {}
            logger.info(f"{conference_name} 发现 tab: {tabs}")
            for tab_id in tabs:
                try:
                    stats = await crawl_single_tab(
                        page=page,
                        conference_name=conference_name,
                        tab_id=tab_id,
                        group_url=group_url,
                        timeout_ms=timeout_ms,
                    )
                    summary[conference_name][tab_id] = stats
                except Exception as e:
                    logger.exception(f"{conference_name}-{tab_id} 抓取失败: {e}")
                    summary[conference_name][tab_id] = {
                        "pages_processed": 0,
                        "failed_pages": 1,
                        "newly_added": 0,
                        "duplicated": 0,
                    }

        await browser.close()

    logger.info("=== CRAWLING SUMMARY ===")
    for conf_name, conf_stats in summary.items():
        logger.info(conf_name)
        for tab_id, stats in conf_stats.items():
            logger.info(
                f"  {tab_id}: pages={stats['pages_processed']}, failed_pages={stats['failed_pages']}, "
                f"newly_added={stats['newly_added']}, duplicated={stats['duplicated']}"
            )
    return 1


if __name__ == "__main__":
    asyncio.run(main1())