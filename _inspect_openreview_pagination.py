import asyncio
from playwright.async_api import async_playwright


TARGETS = [
    ("2022", "https://openreview.net/group?id=NeurIPS.cc/2022/Conference"),
    ("2023", "https://openreview.net/group?id=NeurIPS.cc/2023/Conference"),
    ("2024-oral", "https://openreview.net/group?id=NeurIPS.cc/2024/Conference#tab-accept-oral"),
    ("2025-oral", "https://openreview.net/group?id=NeurIPS.cc/2025/Conference#tab-accept-oral"),
]

TAB_IDS = [
    "accepted-papers",
    "rejected-papers-opted-in-public",
    "tab-accept-oral",
    "tab-accept-spotlight",
    "tab-accept-poster",
    "tab-reject",
    "accept-oral",
    "accept-spotlight",
    "accept-poster",
    "reject",
]


async def inspect_page(page, label, url):
    print("=" * 80)
    print(f"[PAGE] {label} -> {url}")
    await page.goto(url, wait_until="domcontentloaded", timeout=120000)
    await page.wait_for_timeout(7000)

    # 全局分页元素探测
    global_info = await page.evaluate(
        """() => {
            const paginations = Array.from(document.querySelectorAll('ul.pagination'));
            const tabLikeIds = Array.from(document.querySelectorAll('div[id]'))
                .map(x => x.id)
                .filter(id => /accept|reject|spotlight|poster|oral|tab/i.test(id));
            return {
                pagination_count: paginations.length,
                pagination_preview: paginations.slice(0, 6).map(p => p.outerHTML.slice(0, 220)),
                right_arrow_count: document.querySelectorAll('li.right-arrow').length,
                disabled_right_arrow_count: document.querySelectorAll('li.right-arrow.disabled').length,
                load_more_btn_count: document.querySelectorAll('button, a').length,
                tab_like_ids: tabLikeIds.slice(0, 80)
            };
        }"""
    )
    print("[GLOBAL]", global_info)

    # 各 tab 容器探测
    for tab in TAB_IDS:
        info = await page.evaluate(
            """(tab) => {
                const root = document.getElementById(tab);
                if (!root) return null;
                const items = root.querySelectorAll('li');
                const titleAnchors = root.querySelectorAll('h4 a[href*="/forum?id="]');
                const paginations = root.querySelectorAll('ul.pagination');
                const rightArrows = root.querySelectorAll('li.right-arrow');
                const rightEnabled = root.querySelectorAll('li.right-arrow:not(.disabled)');
                const rightDisabled = root.querySelectorAll('li.right-arrow.disabled');
                const active = root.querySelector('li.active a');
                const nextStep = Array.from(root.querySelectorAll('li.right-arrow a span'))
                    .map(x => x.textContent?.trim() || '')
                    .filter(Boolean);

                return {
                    tab,
                    li_count: items.length,
                    title_anchor_count: titleAnchors.length,
                    pagination_count: paginations.length,
                    right_arrow_count: rightArrows.length,
                    right_enabled_count: rightEnabled.length,
                    right_disabled_count: rightDisabled.length,
                    active_page: active ? active.textContent.trim() : null,
                    right_arrow_symbols: nextStep,
                    pagination_html_preview: paginations[0] ? paginations[0].outerHTML.slice(0, 300) : null
                };
            }""",
            tab,
        )
        if info:
            print("[TAB]", info)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        for label, url in TARGETS:
            try:
                await inspect_page(page, label, url)
            except Exception as e:
                print(f"[ERROR] {label}: {e}")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

