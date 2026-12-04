import asyncio
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

# Ensure Windows terminal doesn't crash on unicode symbols
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from db.database import upsert_job, get_job_by_id
from modules.live_dom_applier import apply_to_job

HTML_FORM_PATH = Path(BASE_DIR) / "scripts" / "ats_test_form.html"
form_uri = HTML_FORM_PATH.resolve().as_uri()

# Seed or refresh the live demo requisition in the database
demo_job = {
    "job_id": "live_antigravity_visual_demo",
    "title": "Generative AI & Agentic Systems Engineer (Fresher / 0-1 Years)",
    "company": "PhonePe AI Labs",
    "location": "Bengaluru / Hyderabad (Hybrid)",
    "job_url": form_uri,
    "portal": "PhonePe Careers ATS",
    "description": "0-1 years experience, Python, LangGraph, Model Context Protocol (MCP), RAG, PyTorch",
    "date_posted": "today",
    "selection_score": 94.0,
    "freshness_score": 28.5,
    "experience_fit_score": 25.0,
    "stack_overlap_score": 30.0,
    "friction_score": 14.0,
    "matching_projects": ["Samvaad AI", "Argus EDA"],
    "tailored_pitch": "B.Tech 2024 AI Graduate (CGPA 8.87) with proven production expertise architecting autonomous multi-agent systems using LangGraph, MCP, and fine-tuned LLMs.",
    "status": "READY_TO_APPLY",
    "application_steps_completed": 0
}

upsert_job(demo_job)

async def main():
    print("=" * 75)
    print("⚡ LAUNCHING ANTIGRAVITY LIVE AGENTIC CHROMIUM RUNNER")
    print("=" * 75)
    print("Target Role:    Generative AI & Agentic Systems Engineer")
    print("Candidate:      Anuj Kesharwani (0.5 Yrs / Fresher)")
    print("ATS Portal:     PhonePe Careers ATS Form")
    print("Visual Mode:    HEADED (Maximized Desktop Window with Antigravity HUD)")
    print("=" * 75)
    print("\nWatch the Chromium window on your screen as the agent:")
    print("  1. Connects to the requisition with the Antigravity HUD toolbar.")
    print("  2. Dynamically locates and tags form fields.")
    print("  3. Highlights active elements with glowing neon cyan spotlights.")
    print("  4. Smoothly populates verified candidate info & attaches Resume PDF.")
    print("  5. Selects the 0-1 years fresher dropdown option accurately.")
    print("  6. Enters the tailored pitch and locks at the Safety Gate.")
    print("  7. Awaits your approval (click the button in the browser or send Telegram /approve)!\n")

    res = await apply_to_job("live_antigravity_visual_demo", headless=False)
    print("\n" + "=" * 75)
    print(f"Runner Finished with Final Status: {res.get('final_status')}")
    print("=" * 75)

if __name__ == "__main__":
    asyncio.run(main())
