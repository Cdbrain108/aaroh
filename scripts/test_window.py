import asyncio
from playwright.async_api import async_playwright

async def main():
    print("Testing Playwright window launch...")
    p = await async_playwright().start()
    b = await p.chromium.launch(headless=False)
    page = await b.new_page()
    await page.goto("https://example.com")
    title = await page.title()
    print("SUCCESS: Browser window opened, title:", title)
    await asyncio.sleep(5)
    await b.close()
    await p.stop()

if __name__ == "__main__":
    asyncio.run(main())
