"""
Targeted Fresher & Early Career Agentic AI / LangGraph / MCP Job Scout
====================================================================
Specifically searches for organizations actively hiring for:
- Agentic AI (LangGraph, CrewAI, Model Context Protocol / MCP, AutoGen)
- Generative AI & LLM Engineering (RAG, LoRA / QLoRA Fine-Tuning, Transformers)
- Early Career / Fresher / 0-2 yrs in Hyderabad, Bengaluru, Remote, India
"""

import os
import sys
import time
import asyncio
from typing import List, Dict, Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from duckduckgo_search import DDGS
from db.database import upsert_job
from modules.job_scout import clean_job_id
from modules.selection_scorer import deterministic_score, load_candidate_profile
from modules.telegram_bot import send_telegram_message


def fetch_live_targeted_jobs() -> List[Dict[str, Any]]:
    ddgs = DDGS()
    discovered = []

    queries = [
        'site:linkedin.com/jobs ("LangGraph" OR "CrewAI" OR "Model Context Protocol" OR "MCP") ("India" OR "Remote")',
        'site:linkedin.com/jobs ("Generative AI Engineer" OR "AI Agent Developer") ("Fresher" OR "0-2 years" OR "Junior") ("India" OR "Remote")',
        'site:naukri.com ("Generative AI" OR "Agentic AI" OR "LangGraph" OR "LLM") ("Fresher" OR "0-1 Years" OR "0-2 Years")',
        '"hiring" ("LangGraph" OR "MCP" OR "Agentic AI" OR "RAG") ("Hyderabad" OR "Bengaluru" OR "Remote")',
        'site:indeed.com ("Generative AI" OR "LLM" OR "AI Agent") ("Hyderabad" OR "Bengaluru" OR "Remote") "Fresher"'
    ]

    for q in queries:
        try:
            results = list(ddgs.text(q, max_results=6))
            for r in results:
                title_raw = r.get("title", "")
                snippet = r.get("body", "")
                url = r.get("href", "")

                # Heuristic cleanup
                company = "Innovative AI Lab"
                if " - " in title_raw:
                    parts = title_raw.split(" - ")
                    title = parts[0].strip()
                    if len(parts) > 1:
                        company = parts[1].split("|")[0].split(" hiring ")[0].strip()
                elif " | " in title_raw:
                    parts = title_raw.split(" | ")
                    title = parts[0].strip()
                    if len(parts) > 1:
                        company = parts[1].strip()
                else:
                    title = title_raw

                portal = "LinkedIn" if "linkedin.com" in url else ("Naukri" if "naukri.com" in url else ("Indeed" if "indeed.com" in url else "Web Signal"))
                jid = clean_job_id(title, company, url)

                # Determine location
                loc = "Remote, India"
                lower_text = (title + " " + snippet).lower()
                if "hyderabad" in lower_text:
                    loc = "Hyderabad, India"
                elif "bengaluru" in lower_text or "bangalore" in lower_text:
                    loc = "Bengaluru, India"
                elif "pune" in lower_text:
                    loc = "Pune, India"
                elif "gurgaon" in lower_text or "noida" in lower_text or "delhi" in lower_text:
                    loc = "Delhi NCR, India"

                discovered.append({
                    "job_id": jid,
                    "title": title[:90],
                    "company": company[:60],
                    "location": loc,
                    "job_url": url,
                    "portal": portal,
                    "description": f"{title}\n\nKey Requirements & Context:\n{snippet}\n\nCore Stack: LangGraph, MCP, Agentic AI, RAG, Python",
                    "date_posted": "Recently (Within 24h)"
                })
            time.sleep(1)
        except Exception as e:
            print(f"[Query '{q}' warning]: {e}")

    return discovered


def run_pipeline():
    print("Scouting live organizations hiring for LangGraph, MCP, Agentic AI & Generative AI...")
    jobs = fetch_live_targeted_jobs()
    profile = load_candidate_profile()

    print(f"Discovered {len(jobs)} candidate postings. Running selection probability scoring...")
    scored_jobs = []

    for j in jobs:
        score_res = deterministic_score(j, profile)
        j["selection_score"] = score_res.selection_probability
        j["status"] = "DISCOVERED"
        j["pitch"] = score_res.tailored_pitch

        # Upsert into database
        upsert_job(j)
        scored_jobs.append(j)

    # Sort by highest selection probability
    scored_jobs.sort(key=lambda x: x["selection_score"], reverse=True)

    print("\n" + "="*80)
    print("TOP MATCHING ROLES FOR ANUJ KESHARWANI (AGENTIC AI / MCP / LANGGRAPH / FRESHER)")
    print("="*80)
    for idx, j in enumerate(scored_jobs[:10], 1):
        print(f"[{idx}] {j['title']} @ {j['company']}")
        print(f"    Location: {j['location']} | Portal: {j['portal']} | Selection Prob: {j['selection_score']}%")
        print(f"    URL: {j['job_url']}")
        print(f"    Tailored Pitch: {j['pitch'][:120]}...")
        print("-" * 80)

    # Send top 3 matches to Telegram
    top_matches = [j for j in scored_jobs if j["selection_score"] >= 75.0]
    if top_matches:
        try:
            tg_text = (
                f"🎯 *AutoApply-MCP: Targeted Fresher Roles Scouted!*\n\n"
                f"Candidate: *Anuj Kesharwani* (B.Tech AI 2024)\n"
                f"Found *{len(top_matches)}* high-probability Agentic AI, MCP & LangGraph positions:\n\n"
            )
            for idx, m in enumerate(top_matches[:3], 1):
                tg_text += f"{idx}. *{m['title']}* @ *{m['company']}*\n"
                tg_text += f"   📍 {m['location']} | ⭐ Score: `{m['selection_score']}%`\n"
                tg_text += f"   🔗 [View Posting]({m['job_url']})\n\n"

            tg_text += f"💻 Open Dashboard: http://localhost:8080"
            asyncio.run(send_telegram_message(tg_text))
            print("[Telegram Alert] Sent top matches notification to your phone!")
        except Exception as e:
            print(f"[Telegram notify error]: {e}")

    return scored_jobs


if __name__ == "__main__":
    run_pipeline()
