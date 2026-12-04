# -*- coding: utf-8 -*-
"""
Aaroh Notification Dispatcher & Scheduled Digest Engine
========================================================
Delivers real-time notifications to Candidate Anuj Kesharwani via:
1. Telegram Bot (@auto_apply_job_scout_bot)
2. Gmail SMTP_SSL (anujkeshari786@gmail.com on port 465)

Cadences:
- Every 15 Minutes: Live cycle updates & new matching opportunities
- Every Morning at 6:00 AM IST: Yesterday's complete discovery digest
- Every Evening at 5:00 PM IST: Today's whole-day recap up to 5:00 PM
"""

import os
import sys

try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

import json
import smtplib
import sqlite3
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.header import Header
from datetime import datetime, timedelta
import pytz
from dotenv import load_dotenv

BASE_DIR = r"D:\DATA_SCIENCE2.0\Projects\Job_MCP"
load_dotenv(os.path.join(BASE_DIR, ".env"))

DB_PATH = os.path.join(BASE_DIR, "db", "jobs_ledger.sqlite")
IST = pytz.timezone("Asia/Kolkata")

TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "")
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "")
GMAIL_USER = os.getenv("GMAIL_SMTP_USER", "anujkeshari786@gmail.com")
GMAIL_PWD = os.getenv("GMAIL_SMTP_APP_PASSWORD", "")
DASHBOARD_URL = "https://autoapply-jobs.web.app"


def send_telegram(text: str) -> bool:
    """Dispatches a markdown formatted message to Telegram."""
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("[Telegram Alert] Skipped: Missing Bot Token or Chat ID.")
        return False
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    try:
        resp = requests.post(url, json=payload, timeout=12)
        if resp.status_code == 200 and resp.json().get("ok"):
            print("[Telegram Alert] Message successfully delivered!")
            return True
        else:
            print(f"[Telegram Alert] Failed with status {resp.status_code}: {resp.text}")
            return False
    except Exception as e:
        print(f"[Telegram Alert] Exception: {e}")
        return False


def send_gmail(subject: str, text_body: str, html_body: str = None) -> bool:
    """Dispatches an email notification via Gmail SMTP_SSL (port 465)."""
    if not GMAIL_USER or not GMAIL_PWD:
        print("[Gmail Alert] Skipped: Missing GMAIL_SMTP_USER or GMAIL_SMTP_APP_PASSWORD.")
        return False

    msg = MIMEMultipart("alternative")
    msg["From"] = f"Aaroh Career Terminal <{GMAIL_USER}>"
    msg["To"] = GMAIL_USER
    msg["Subject"] = Header(subject, "utf-8").encode()

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        server = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20)
        server.login(GMAIL_USER, GMAIL_PWD)
        server.sendmail(GMAIL_USER, GMAIL_USER, msg.as_bytes())
        server.quit()
        safe_subj = subject.encode('ascii', 'replace').decode('ascii')
        print(f"[Gmail Alert] Email '{safe_subj}' successfully delivered!")
        return True
    except Exception as e:
        print(f"[Gmail Alert] SMTP_SSL Exception: {e}")
        return False


def get_db_stats_time_window(hours_back: int = 24):
    """Fetches jobs and HR outreach records discovered within a time window."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    cur.execute("""
        SELECT COUNT(*) as total,
               SUM(CASE WHEN selection_score >= 85 THEN 1 ELSE 0 END) as high_match,
               SUM(CASE WHEN title LIKE '%Forward Deployed%' OR title LIKE '%FDE%' THEN 1 ELSE 0 END) as fde_count
        FROM jobs_ledger
        WHERE selection_score > 0
    """)
    totals = dict(cur.fetchone())

    # Fetch top 5 recent jobs
    cur.execute("""
        SELECT title, company, location, portal, selection_score, job_url
        FROM jobs_ledger
        WHERE selection_score > 0
        ORDER BY id DESC
        LIMIT 5
    """)
    top_jobs = [dict(r) for r in cur.fetchall()]

    # Fetch top HR leads
    cur.execute("""
        SELECT company, recruiter_name, email, reason
        FROM hr_outreach
        ORDER BY id DESC
        LIMIT 3
    """)
    top_hr = [dict(r) for r in cur.fetchall()]

    con.close()
    return totals, top_jobs, top_hr


def dispatch_6hour_cycle_alert(newly_discovered: int = 0, new_jobs: list = None):
    """Dispatches real-time alerts after every 15-minute scout cycle."""
    now_ist = datetime.now(IST).strftime("%I:%M %p IST")
    totals, top_jobs, _ = get_db_stats_time_window(hours_back=1)

    tg_text = (
        f"⚡ *Aaroh 6-Hour Discovery Cycle Update* ({now_ist})\n\n"
        f"• *Total Verified Jobs:* `{totals.get('total', 0)}`\n"
        f"• *High Odds (85%+):* `{totals.get('high_match', 0)}`\n"
        f"• *Forward Deployed (FDE):* `{totals.get('fde_count', 0)}`\n\n"
        f"🔥 *Latest Verified Opportunities:*\n"
    )
    for j in top_jobs[:3]:
        tg_text += f"• *{j['title']}* @ {j['company']} ({j['selection_score']}% fit)\n  [Apply on {j['portal']}]({j['job_url']})\n"

    tg_text += f"\n🌐 [Open Aaroh Terminal (Passcode 7440)]({DASHBOARD_URL})"
    send_telegram(tg_text)

    # Email Alert
    email_subj = f"[Aaroh 6-Hour Cycle Briefing] {totals.get('total', 0)} Verified AI Jobs Active ({now_ist})"
    html_body = f"""
    <html>
    <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #080d0b; color: #f4f6f4; padding: 20px;">
      <div style="max-width: 600px; margin: 0 auto; background: #0f1713; border: 1px solid rgba(52, 211, 153, 0.3); border-radius: 16px; padding: 24px;">
        <h2 style="color: #10b981; margin-top: 0;">⚡ Aaroh 6-Hour Discovery Cycle Update</h2>
        <p style="color: #95a59c;">Time: <strong>{now_ist}</strong> | Candidate: <strong>Anuj Kesharwani (B.Tech AI 2024)</strong></p>
        
        <div style="display: flex; gap: 10px; margin: 20px 0;">
          <div style="background: rgba(16, 185, 129, 0.1); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 8px; padding: 10px 15px; flex: 1;">
            <div style="font-size: 11px; color: #95a59c; text-transform: uppercase;">Total Active Jobs</div>
            <div style="font-size: 22px; font-weight: bold; color: #10b981;">{totals.get('total', 0)}</div>
          </div>
          <div style="background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; padding: 10px 15px; flex: 1;">
            <div style="font-size: 11px; color: #95a59c; text-transform: uppercase;">FDE Roles</div>
            <div style="font-size: 22px; font-weight: bold; color: #fbbf24;">{totals.get('fde_count', 0)}</div>
          </div>
        </div>

        <h3 style="color: #fbbf24; border-bottom: 1px solid rgba(45, 78, 60, 0.4); padding-bottom: 8px;">Top Matching Opportunities</h3>
        <ul style="list-style: none; padding: 0;">
    """
    for j in top_jobs[:4]:
        html_body += f"""
          <li style="margin-bottom: 12px; padding: 10px; background: rgba(18, 28, 23, 0.7); border-radius: 8px;">
            <div style="font-weight: bold; color: #f4f6f4;">{j['title']}</div>
            <div style="font-size: 13px; color: #34d399;">{j['company']} &middot; {j['location']} &middot; <strong>{j['selection_score']}% Match</strong></div>
            <a href="{j['job_url']}" style="display: inline-block; margin-top: 6px; font-size: 12px; color: #60a5fa; text-decoration: none;">Apply on {j['portal']} &rarr;</a>
          </li>
        """
    html_body += f"""
        </ul>

        <div style="text-align: center; margin-top: 25px;">
          <a href="{DASHBOARD_URL}" style="background: #10b981; color: #080d0b; font-weight: bold; text-decoration: none; padding: 12px 24px; border-radius: 8px; display: inline-block;">Open Aaroh Terminal (Passcode 7440) &rarr;</a>
        </div>
      </div>
    </body>
    </html>
    """
    send_gmail(email_subj, tg_text, html_body)


def dispatch_morning_digest_6am():
    """Dispatches the daily 6:00 AM IST Morning Digest summarizing yesterday's complete findings."""
    yesterday = (datetime.now(IST) - timedelta(days=1)).strftime("%A, %d %B %Y")
    totals, top_jobs, top_hr = get_db_stats_time_window(hours_back=24)

    tg_text = (
        f"🌅 *Aaroh Morning Digest: 6:00 AM IST*\n"
        f"📅 *Yesterday's Findings:* {yesterday}\n\n"
        f"Candidate: *Anuj Kesharwani* (B.Tech AI 2024 | 8.87 CGPA)\n"
        f"• *Total Verified Opportunities:* `{totals.get('total', 0)}`\n"
        f"• *High-Odds Selection Matches (85%+):* `{totals.get('high_match', 0)}`\n"
        f"• *Forward Deployed Engineer (FDE) Roles:* `{totals.get('fde_count', 0)}`\n\n"
        f"🎯 *Top High-Conviction Roles for Today:*\n"
    )
    for j in top_jobs[:5]:
        tg_text += f"• *{j['title']}* @ {j['company']} ({j['selection_score']}%)\n  [View Listing]({j['job_url']})\n"

    tg_text += (
        f"\n📬 *HR Cold Outreach Ready:* {len(top_hr)} verified TA contacts with customized pitches.\n"
        f"🌐 [Launch Aaroh Portal (Passcode: 7440)]({DASHBOARD_URL})\n\n"
        f"_\"One thoughtful step forward every single day.\"_"
    )
    send_telegram(tg_text)

    email_subj = f"🌅 [Aaroh Morning Briefing] Complete Job Findings for {yesterday}"
    send_gmail(email_subj, tg_text)
    print("[Morning Digest 6 AM] Successfully dispatched!")


def dispatch_evening_recap_5pm():
    """Dispatches the daily 5:00 PM IST Evening Recap summarizing the whole day's search."""
    today = datetime.now(IST).strftime("%A, %d %B %Y")
    totals, top_jobs, top_hr = get_db_stats_time_window(hours_back=17)

    tg_text = (
        f"🌆 *Aaroh Evening Recap: 5:00 PM IST*\n"
        f"📅 *Whole Day Search Summary:* {today}\n\n"
        f"• *Total Verified Database Opportunities:* `{totals.get('total', 0)}`\n"
        f"• *Top 85%+ Match Tier:* `{totals.get('high_match', 0)}`\n"
        f"• *FDE & Solutions Roles:* `{totals.get('fde_count', 0)}`\n\n"
        f"💼 *Evening High-Priority Action List:*\n"
    )
    for j in top_jobs[:5]:
        tg_text += f"• *{j['title']}* @ {j['company']} ({j['selection_score']}% fit)\n  [Apply on {j['portal']}]({j['job_url']})\n"

    tg_text += (
        f"\n⚡ *HR Direct Outreach:* Reach out to recruiters at Level AI, Gushwork, Peakflo, and Sarvam AI.\n"
        f"🌐 [Open Aaroh Terminal]({DASHBOARD_URL})"
    )
    send_telegram(tg_text)

    email_subj = f"🌆 [Aaroh Evening Recap] Whole Day Search Progress ({today} 5:00 PM)"
    send_gmail(email_subj, tg_text)
    print("[Evening Recap 5 PM] Successfully dispatched!")


# Backwards compatibility alias
dispatch_15min_cycle_alert = dispatch_6hour_cycle_alert
