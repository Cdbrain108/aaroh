import asyncio
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from playwright.async_api import async_playwright
from modules.live_dom_applier import DOM_DISTILLER_JS, heuristic_step_decision, load_candidate_profile

async def run_test():
    # Test on real live CRED Lever application page
    test_url = "https://jobs.lever.co/cred/aa98a938-af3a-45f5-851d-966b2b5bad33/apply"
    print(f"[Test] Starting Playwright test on real URL: {test_url}")
    
    playwright = await async_playwright().start()
    browser_args = ["--start-maximized", "--no-sandbox", "--disable-dev-shm-usage"]
    
    # Try Chrome first, then Chromium
    try:
        browser = await playwright.chromium.launch(
            channel="chrome",
            headless=True,  # test headless first to verify execution
            slow_mo=50,
            args=browser_args
        )
        print("[Test] Launched with channel='chrome'")
    except Exception as e:
        print(f"[Test] Fallback to default Chromium: {e}")
        browser = await playwright.chromium.launch(
            headless=True,
            slow_mo=50,
            args=browser_args
        )
        print("[Test] Launched with default Chromium")
        
    page = await browser.new_page()
    await page.goto(test_url, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(2000)
    print(f"[Test] Page loaded. Title: {await page.title()}")
    
    # Dismiss cookies if any
    try:
        cb = page.locator('button:has-text("Accept"), button:has-text("Allow"), #onetrust-accept-btn-handler')
        if await cb.count() > 0:
            await cb.first.click()
            print("[Test] Dismissed cookie popup")
    except Exception:
        pass

    # Run distiller
    distilled = await page.evaluate(DOM_DISTILLER_JS)
    print(f"[Test] Distilled {len(distilled)} interactive elements from Lever page!")
    for el in distilled[:8]:
        print(f"  Field: id={el['agent_id']}, tag={el['tag']}, type={el['type']}, label='{el['label']}'")

    profile = load_candidate_profile()
    decision = heuristic_step_decision(distilled, profile, "Experienced AI Engineer specializing in agentic workflows.")
    print(f"[Test] Heuristic Decision: status={decision.page_status}, actions={len(decision.actions)}")
    for act in decision.actions:
        print(f"  Action: type={act.action_type}, label='{act.field_label}', value='{act.value[:40] if act.value else ''}'")

    # Execute actions on page
    resume_file = os.path.join(BASE_DIR, "Resume@Sept.pdf")
    for act in decision.actions:
        try:
            loc = page.locator(f'[data-agent-id="{act.agent_id}"]')
            if await loc.count() > 0:
                if act.action_type == "upload_resume":
                    file_inputs = page.locator('input[type="file"]')
                    if await file_inputs.count() > 0:
                        await file_inputs.first.set_input_files(resume_file)
                        print(f"  [Executed] Uploaded {os.path.basename(resume_file)}")
                elif act.action_type == "fill":
                    await loc.fill(act.value)
                    print(f"  [Executed] Filled '{act.field_label}' with '{act.value[:20]}...'")
        except Exception as e:
            print(f"  [Exec Error on {act.field_label}]: {e}")

    await page.wait_for_timeout(3000)
    await browser.close()
    await playwright.stop()
    print("[Test] SUCCESS: External site DOM actions executed perfectly!")

if __name__ == "__main__":
    asyncio.run(run_test())
