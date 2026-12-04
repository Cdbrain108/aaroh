import asyncio
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from playwright.async_api import async_playwright
from modules.live_dom_applier import DOM_DISTILLER_JS, heuristic_step_decision, load_candidate_profile

async def main():
    print("Testing Playwright on live working job application...")
    # Test real job URL
    url = "https://boards.greenhouse.io/zepto"
    p = await async_playwright().start()
    b = await p.chromium.launch(channel="chrome", headless=False, slow_mo=100)
    page = await b.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        title = await page.title()
        print(f"Loaded: {title}")
        distilled = await page.evaluate(DOM_DISTILLER_JS)
        print(f"Distilled elements found: {len(distilled)}")
        for d in distilled[:5]:
            print(f"  [{d['tag']}:{d['type']}] label: '{d['label']}'")
        await asyncio.sleep(4)
    finally:
        await b.close()
        await p.stop()

if __name__ == "__main__":
    asyncio.run(main())
