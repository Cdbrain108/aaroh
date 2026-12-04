"""
Targeted Live Scraper & Harvester for Anuj Kesharwani (Fresher / AI Agent / LangGraph / MCP / GenAI)
====================================================================================================
Collects real, actively hiring job postings across LinkedIn and Indeed, scores them using the
4-Factor Selection Probability Scorer tuned for an elite 2024 AI Graduate, upserts into the SQLite
jobs ledger, and dispatches an alert to Telegram.
"""

import os
import sys
import time
import asyncio
import hashlib
from typing import List, Dict, Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from jobspy import scrape_jobs
from db.database import upsert_job, get_pipeline_stats
from modules.selection_scorer import deterministic_score, load_candidate_profile
from modules.telegram_bot import send_telegram_message


def clean_job_id(title: str, company: str, url: str) -> str:
    raw = f"{title.lower()}_{company.lower()}_{url}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def harvest_targeted_jobs():
    search_configs = [
        {"term": "Generative AI Fresher", "loc": "India", "sites": ["linkedin", "indeed"]},
        {"term": "AI Agent Developer", "loc": "Hyderabad, India", "sites": ["linkedin", "indeed"]},
        {"term": "AI Agent", "loc": "Bengaluru, India", "sites": ["linkedin", "indeed"]},
        {"term": "LangChain", "loc": "India", "sites": ["linkedin", "indeed"]},
        {"term": "LLM Engineer", "loc": "Remote", "sites": ["indeed"]}
    ]

    all_harvested = {}
    profile = load_candidate_profile()

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting Live Job Harvesting for Anuj Kesharwani...")

    for cfg in search_configs:
        term = cfg["term"]
        loc = cfg["loc"]
        sites = cfg["sites"]
        print(f"\n--> Scraping {sites} for '{term}' in '{loc}'...")
        try:
            df = scrape_jobs(
                site_name=sites,
                search_term=term,
                location=loc,
                results_wanted=8,
                hours_old=72,
                country_indeed='india'
            )
            if df is not None and not df.empty:
                print(f"    Found {len(df)} postings.")
                for _, row in df.iterrows():
                    title = str(row.get("title", "AI Engineer")).strip()
                    company = str(row.get("company", "Tech Enterprise")).strip()
                    location = str(row.get("location", loc)).strip()
                    url = str(row.get("job_url", "")).strip()
                    portal = str(row.get("site", "LinkedIn")).capitalize()
                    desc = str(row.get("description", "")).strip()
                    date_p = str(row.get("date_posted", "Recently")).strip()

                    jid = clean_job_id(title, company, url)
                    if jid not in all_harvested:
                        all_harvested[jid] = {
                            "job_id": jid,
                            "title": title,
                            "company": company,
                            "location": location,
                            "job_url": url,
                            "portal": portal,
                            "description": desc or f"Hiring for {title} at {company} ({location}). Stack: Generative AI, LLM, Agentic Workflows.",
                            "date_posted": date_p
                        }
            else:
                print("    No jobs returned for this query.")
        except Exception as e:
            print(f"    [Scrape Error]: {e}")
        time.sleep(1)

    print(f"\nTotal unique postings collected: {len(all_harvested)}")
    print("Running Selection Probability Scoring & Database Upsert...")

    scored_list = []
    for jid, job in all_harvested.items():
        score_res = deterministic_score(job, profile)
        job["selection_score"] = score_res.selection_probability
        job["status"] = "DISCOVERED"
        job["pitch"] = score_res.tailored_pitch
        job["reasoning"] = score_res.reasoning

        # Save to database
        upsert_job(job)
        scored_list.append(job)

    # Sort descending by score
    scored_list.sort(key=lambda x: x["selection_score"], reverse=True)

    print("\n" + "="*85)
    print("TOP ACTUALLY HIRING ORGANIZATIONS FOR ANUJ KESHARWANI (AGENTIC AI / MCP / FRESHER)")
    print("="*85)
    for idx, j in enumerate(scored_list[:15], 1):
        print(f"[{idx:02d}] {j['title']} @ {j['company']}")
        print(f"     [Loc] {j['location']} | [Portal] {j['portal']} | [Score] {j['selection_score']}%")
        print(f"     [Link] {j['job_url']}")
        print(f"     [Pitch] {j['pitch'][:110]}...")
        print("-" * 85)

    stats = get_pipeline_stats()
    print(f"\nUpdated Pipeline Ledger Stats: {stats}")

    # Dispatch Telegram Alert for Top Matches
    top_matches = [j for j in scored_list if j["selection_score"] >= 75.0]
    if top_matches:
        try:
            tg_text = (
                f"🎯 *AutoApply-MCP: Live Roles Scouted!*\n\n"
                f"Candidate: *Anuj Kesharwani* (B.Tech AI 2024)\n"
                f"⚡ Scouted *{len(all_harvested)}* postings | *{len(top_matches)}* High-Fit Matches:\n\n"
            )
            for idx, m in enumerate(top_matches[:5], 1):
                clean_title = m['title'].replace('*', '')
                clean_co = m['company'].replace('*', '')
                tg_text += f"{idx}. *{clean_title}*\n"
                tg_text += f"   🏢 {clean_co} | 📍 {m['location']}\n"
                tg_text += f"   ⭐ Match Score: `{m['selection_score']}%`\n"
                tg_text += f"   🔗 [View Job Opening]({m['job_url']})\n\n"

            tg_text += f"📊 Total in Ledger: `{stats.get('total_jobs', len(scored_list))}`\n"
            tg_text += f"💻 Open Dashboard: http://localhost:8080"

            asyncio.run(send_telegram_message(tg_text))
            print("\n[Telegram Notification Sent] Top matching jobs sent to your phone!")
        except Exception as e:
            print(f"[Telegram Alert Exception]: {e}")

    return scored_list


if __name__ == "__main__":
    harvest_targeted_jobs()
