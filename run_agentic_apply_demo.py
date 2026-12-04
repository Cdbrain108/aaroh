# -*- coding: utf-8 -*-
import sys
import os
import asyncio

sys.stdout.reconfigure(encoding="utf-8")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from modules.live_dom_applier import apply_to_job, verify_candidate_resume

async def main():
    job_id = "72f69334ce16dd02"
    resume_path = "D:\\Anuj_Kesharwani_Resume.pdf"

    print("======================================================================")
    print("🚀 LAUNCHING LIVING DOM AGENTIC STAGING SESSION")
    print(f"Candidate: Anuj Kesharwani")
    print(f"Target Job ID: {job_id}")
    print(f"Target Requisition: Drivetrain (Engineering Intern - Gen AI for FP&A Platform)")
    print(f"Resume: {resume_path}")
    print("======================================================================")

    # 1. Verify candidate resume
    is_valid, resolved_path, msg = verify_candidate_resume(resume_path)
    print(f"[Resume Check] Valid: {is_valid} | {msg}")
    if not is_valid:
        print("[Error] Resume invalid or missing!")
        return

    # 2. Launch headed living DOM agent
    print("\n[Antigravity Agent] Launching visible Chrome window...")
    res = await apply_to_job(
        job_id=job_id,
        headless=False,
        allow_submit=False
    )
    print(f"\n[Antigravity Agent] Session finished with status: {res.get('status')}")
    print(f"Details: {res.get('message') or res.get('reasoning')}")

if __name__ == "__main__":
    asyncio.run(main())
