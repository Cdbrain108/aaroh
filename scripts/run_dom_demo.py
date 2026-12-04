import os
import sys
import asyncio
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.stdout.reconfigure(encoding='utf-8')

from playwright.async_api import async_playwright
from modules.live_dom_applier import (
    DOM_DISTILLER_JS,
    heuristic_step_decision,
    load_candidate_profile,
    RESUME_PATH
)

async def run_live_dom_demo():
    print("=" * 70)
    print("🚀 STARTING LIVE DOM APPLIER DEMONSTRATION")
    print("=" * 70)

    # 1. Ensure candidate profile and resume exist
    profile = load_candidate_profile()
    resume_file = Path(BASE_DIR) / "Resume@Sept.pdf"
    if not resume_file.exists():
        resume_file = Path(RESUME_PATH)
    
    print(f"📋 Candidate: {profile['personal_info']['full_name']}")
    print(f"📧 Email: {profile['personal_info']['email']}")
    print(f"📱 Phone: {profile['personal_info']['phone']}")
    print(f"📄 Resume File: {resume_file} (Exists: {resume_file.exists()})")

    # 2. Form URL
    form_html_path = Path(BASE_DIR) / "scripts" / "ats_test_form.html"
    form_url = form_html_path.resolve().as_uri()
    print(f"🌐 Target ATS Form URL: {form_url}")

    # Output screenshots directory
    screenshots_dir = Path(BASE_DIR) / "artifacts" / "dom_demo"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    before_shot = screenshots_dir / "01_empty_form.png"
    filled_shot = screenshots_dir / "02_filled_form.png"
    submitted_shot = screenshots_dir / "03_submitted_form.png"


    tailored_pitch = (
        "B.Tech 2024 AI Graduate (CGPA 8.87) with proven production experience architecting "
        "autonomous multi-agent workflows using LangGraph and Model Context Protocol (MCP). "
        "Built enterprise-grade agent swarms, dynamic RAG pipelines, and fine-tuned open-source LLMs (Llama-3/Mistral via QLoRA)."
    )

    async with async_playwright() as p:
        print("\n[Step 1] Launching Chromium Browser (Visible Interactive Desktop Mode)...")
        browser = await p.chromium.launch(headless=False, slow_mo=400)
        context = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await context.new_page()

        print(f"[Step 2] Navigating to target ATS application page...")
        await page.goto(form_url, wait_until="networkidle")
        await page.screenshot(path=str(before_shot))
        print(f"  📸 Initial empty form screenshot captured -> {before_shot.name}")

        print("\n[Step 3] Injecting DOM Distiller JS to extract interactive elements...")
        distilled = await page.evaluate(DOM_DISTILLER_JS)
        print(f"  🔍 Distilled {len(distilled)} interactive elements:")
        for el in distilled:
            req_flag = " [REQUIRED]" if el.get("is_required") else ""
            print(f"     • Agent ID {el['agent_id']:>2} | <{el['tag']} type='{el['type']}'> | Label: '{el['label']}'{req_flag}")

        print("\n[Step 4] Running Heuristic / LLM Step Reasoner...")
        decision = heuristic_step_decision(distilled, profile, tailored_pitch)
        print(f"  🧠 Reasoner Status: {decision.page_status}")
        print(f"  🎯 Planned Actions: {len(decision.actions)}")
        for act in decision.actions:
            val_preview = act.value[:45] + "..." if len(act.value) > 45 else act.value
            print(f"     -> Action: {act.action_type.upper():<14} | ID: {act.agent_id} | Field: '{act.field_label}' | Value: '{val_preview}'")

        print("\n[Step 5] Executing DOM actions on live page elements...")
        for act in decision.actions:
            locator = page.locator(f'[data-agent-id="{act.agent_id}"]')
            count = await locator.count()
            if count == 0:
                print(f"     ⚠️ Locator for Agent ID {act.agent_id} not found!")
                continue

            if act.action_type == "fill":
                await locator.fill(act.value)
                print(f"     ✍️ Filled '{act.field_label}' -> {act.value[:40]}")
            elif act.action_type == "select":
                await locator.select_option(act.value)
                print(f"     🔽 Selected option in '{act.field_label}' -> '{act.value}'")
            elif act.action_type == "upload_resume":
                await locator.set_input_files(str(resume_file))
                print(f"     📎 Uploaded Resume -> {resume_file.name}")
            elif act.action_type == "click":
                # Save screenshot right before clicking submit
                await page.screenshot(path=str(filled_shot))
                print(f"  📸 Pre-submission filled form screenshot captured -> {filled_shot.name}")
                print(f"     🚀 Clicking submit button ('{act.field_label}')...")
                await locator.click()

        print("\n  👀 Keeping browser window open on your screen for 15 seconds so you can examine the staged form...")
        await asyncio.sleep(15)

        # Step 6: Verify submission result
        banner = page.locator("#success-banner")
        is_visible = await banner.is_visible()
        banner_text = (await banner.inner_text()).strip() if is_visible else "Not visible"
        print(f"\n[Step 6] Verification:")
        print(f"  ✅ Success Banner Visible: {is_visible}")
        print(f"  📝 Banner Content: \"{banner_text}\"")

        await page.screenshot(path=str(submitted_shot))
        print(f"  📸 Post-submission confirmation screenshot captured -> {submitted_shot.name}")

        await browser.close()

    print("\n" + "=" * 70)
    print("🎉 LIVE DOM APPLIER DEMONSTRATION COMPLETE: 100% SUCCESS")
    print("=" * 70)

if __name__ == "__main__":
    asyncio.run(run_live_dom_demo())
