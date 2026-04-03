import asyncio
from playwright.async_api import async_playwright


async def main():
    url = "https://openreview.net/group?id=NeurIPS.cc/2025/Conference#tab-accept-spotlight"
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(7000)

        selectors = [
            "xpath=//div[@id='accept-spotlight']//li[contains(@class,'right-arrow')]/a",
            "xpath=//div[@id='tab-accept-spotlight']//li[contains(@class,'right-arrow')]/a",
            "xpath=//div[@id='accept-spotlight']//li[contains(@class,'disabled') and contains(@class,'right-arrow')]",
            "xpath=//div[@id='accept-spotlight']//li[contains(@class,'right-arrow') and not(contains(@class,'disabled'))]/a",
            ".pagination li",
            ".pagination li a",
            "a[aria-label*='Next']",
            "button[aria-label*='Next']",
        ]
        for sel in selectors:
            count = await page.locator(sel).count()
            print(f"{sel} -> {count}")

        arrows = page.locator("xpath=//div[@id='accept-spotlight']//li[contains(@class,'right-arrow')]/a")
        arrow_count = await arrows.count()
        print("right-arrow anchors:", arrow_count)
        for i in range(arrow_count):
            item = arrows.nth(i)
            try:
                vis = await item.is_visible()
                txt = (await item.inner_text()).strip()
                print(f"  idx={i}, visible={vis}, text={txt!r}")
            except Exception as e:
                print(f"  idx={i}, inspect failed: {e}")

        # 尝试点击末尾翻页按钮（通常是 »，更稳定）
        try:
            await arrows.nth(arrow_count - 1).click(timeout=3000)
            await page.wait_for_timeout(1500)
            active = await page.locator(
                "xpath=//div[@id='accept-spotlight']//li[contains(@class,'active')]/a"
            ).inner_text()
            print("after click active page:", active)
        except Exception as e:
            print("click test failed:", e)

        html = await page.evaluate(
            """() => {
                const root = document.querySelector('#accept-spotlight') || document.querySelector('#tab-accept-spotlight') || document.body;
                const ul = root.querySelector('ul.pagination');
                return ul ? ul.outerHTML : 'NO_PAGINATION';
            }"""
        )
        print("PAGINATION:", html[:1200])
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

