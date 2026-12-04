import os
import sys
import re
import json
import asyncio
from datetime import datetime
from typing import Dict, Any, List, Optional
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from dotenv import load_dotenv
from db.database import get_pipeline_stats

load_dotenv()

_last_processed_update_id = 0


def get_telegram_creds() -> tuple[str, str]:
    token = os.getenv("TG_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TG_CHAT_ID", "").strip()

    return token, chat_id


async def send_telegram_message(text: str, parse_mode: str = "Markdown") -> Dict[str, Any]:
    """
    Sends a message via the Telegram Bot HTTP API.
    Gracefully logs to stdout if credentials are not configured.
    """
    if os.getenv('DRY_RUN', '').lower() == 'true':
        return {'status': 'dry_run'}
    token, chat_id = get_telegram_creds()
    if not token or not chat_id:
        print(f"[Telegram Logger (Unconfigured)]: \n{text}\n")
        return {
            "status": "simulated",
            "message": "Telegram credentials not set. Message logged to server output."
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True
    }

    try:
        loop = asyncio.get_event_loop()
        resp = await loop.run_in_executor(
            None,
            lambda: requests.post(url, json=payload, timeout=8)
        )
        if resp.status_code == 200:
            payload = resp.json()
            return {"status": "sent" if payload.get("ok") is True else "error", "response": payload}
        else:
            print(f"[Telegram API Error]: {resp.text}")
            return {"status": "error", "response": resp.text}
    except Exception as e:
        print(f"[Telegram Network Error]: {type(e).__name__}")
        return {"status": "error", "error": type(e).__name__}


async def alert_stage1_cycle_started(roles: List[str], interval_hours: int = 4):
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    text = (
        f"🚀 *AutoApply-MCP: Pipeline Cycle Started*\n\n"
        f"⏰ *Timestamp:* `{ts}`\n"
        f"🎯 *Target Roles:* {', '.join(roles[:3])}\n"
        f"🔄 *Scheduler Cadence:* Every {interval_hours} hours\n"
        f"⚡ *Phase:* Initializing Multi-Board JobSpy + DuckDuckGo Scraping..."
    )
    return await send_telegram_message(text)


async def alert_stage2_discovery_summary(total_scraped: int, high_odds_count: int):
    text = (
        f"📊 *AutoApply-MCP: Discovery & Selection Scoring Complete*\n\n"
        f"🔍 *Total Jobs Scraped:* `{total_scraped}`\n"
        f"🎯 *High-Odds Matches (>= 78%):* `{high_odds_count}`\n"
        f"✅ *Queue Status:* High-probability opportunities queued for persistent Live DOM application & HR outreach."
    )
    return await send_telegram_message(text)


async def alert_stage3_dom_application(
    company: str,
    role: str,
    score: float,
    steps_count: int,
    final_status: str,
    job_url: str
):
    status_icon = "✅" if final_status == "APPLIED_SUCCESSFULLY" else "⚠️"
    text = (
        f"{status_icon} *AutoApply-MCP: Live DOM Browser Application*\n\n"
        f"🏢 *Company:* `{company}`\n"
        f"💼 *Role:* `{role}`\n"
        f"📈 *Selection Score:* `{score}%`\n"
        f"🛠️ *DOM Steps Executed:* `{steps_count}`\n"
        f"📌 *Status:* `{final_status}`\n"
        f"🔗 [Job Link]({job_url})"
    )
    return await send_telegram_message(text)


async def alert_interactive_dom_approval_gate(
    job_id: str,
    job_title: str,
    company: str,
    location: str,
    selection_score: float,
    tailored_pitch: str,
    job_url: str,
    filled_fields: Optional[Dict[str, str]] = None
):
    fields_summary = ""
    if filled_fields:
        fields_summary = "\n".join([f"• *{k}:* `{v}`" for k, v in list(filled_fields.items())[:6]])
    else:
        fields_summary = (
            f"• *Candidate:* `Anuj Kesharwani`\n"
            f"• *Email:* `anujkeshari786@gmail.com`\n"
            f"• *Phone:* `+91 7440620031`\n"
            f"• *Degree:* `B.Tech AI 2024 (SAGE University, 8.87 CGPA)`\n"
            f"• *Specialization:* `LangGraph, MCP, LoRA Fine-Tuning, RAG`\n"
            f"• *Resume:* `config/Resume.pdf Attached`"
        )

    text = (
        f"🚨 *LIVE DOM APPLICATION APPROVAL GATE* 🚨\n\n"
        f"🏢 *Company:* `{company}`\n"
        f"💼 *Role:* `{job_title}`\n"
        f"📍 *Location:* `{location}`\n"
        f"⭐ *Selection Odds:* `{selection_score}%`\n"
        f"🔗 [View Job Posting]({job_url})\n\n"
        f"📝 *Prepared Form Fields for Submission:*\n"
        f"{fields_summary}\n\n"
        f"💡 *Tailored Pitch:*\n"
        f"_{tailored_pitch[:220]}..._\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👉 *To Authorize Browser Submission:*\n"
        f"`/approve {job_id}`\n\n"
        f"👉 *To Skip / Reject:*\n"
        f"`/reject {job_id}`"
    )
    return await send_telegram_message(text)


async def alert_stage4_hr_outreach(
    recruiter_name: str,
    company: str,
    email: str,
    confidence_score: float,
    outreach_status: str
):
    status_badge = "✉️ SENT (Live SMTP)" if outreach_status == "SENT" else "📝 DRAFT (Dry Run Safe)"
    text = (
        f"🤝 *AutoApply-MCP: HR Cold Outreach Report*\n\n"
        f"👤 *Recruiter:* `{recruiter_name}`\n"
        f"🏢 *Company:* `{company}`\n"
        f"📫 *Resolved Email:* `{email}`\n"
        f"🛡️ *Hunter/MX Confidence:* `{confidence_score}%`\n"
        f"🚦 *Outreach State:* `{status_badge}`\n"
        f"📎 *Resume:* `config/Resume.pdf Attached`"
    )
    return await send_telegram_message(text)


async def alert_demo_data_generated(stats: Dict[str, Any]):
    text = (
        f"🎉 *AutoApply-MCP: Demo Pipeline Data Loaded*\n\n"
        f"💼 *Total Jobs:* `{stats.get('total_jobs', 0)}`\n"
        f"🎯 *High-Odds (>= 78%):* `{stats.get('high_probability_jobs', 0)}`\n"
        f"🤖 *Submitted via Live DOM:* `{stats.get('applications_submitted', 0)}`\n"
        f"⏸️ *Paused for Review:* `{stats.get('paused_for_review', 0)}`\n"
        f"📫 *HR Contacts Found:* `{stats.get('hr_total', 0)}`\n"
        f"🚀 *Dashboard:* Ready for interactive testing at `http://localhost:8080`"
    )
    return await send_telegram_message(text)


async def poll_telegram_commands_once():
    from modules.telegram_commands import poll_once
    return await poll_once()
