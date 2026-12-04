import os
import sys
import asyncio
import re

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from jobspy import scrape_jobs
from db.database import upsert_job, SessionLocal, JobPosting
from modules.url_validator import check_url_health, IRRELEVANT_TITLES
from modules.selection_scorer import score_job
from modules.job_scout import clean_job_id


SEARCH_TRACKS = [
    # Hyderabad Focus (Local Startups & Tech Centers)
    {"term": "Junior AI Engineer", "loc": "Hyderabad, India", "results": 20},
    {"term": "Generative AI Engineer", "loc": "Hyderabad, India", "results": 20},
    {"term": "AI Intern", "loc": "Hyderabad, India", "results": 15},
    {"term": "Machine Learning Fresher", "loc": "Hyderabad, India", "results": 15},
    {"term": "Python AI Trainee", "loc": "Hyderabad, India", "results": 15},
    
    # Bengaluru Focus
    {"term": "Generative AI Fresher", "loc": "Bengaluru, India", "results": 20},
    {"term": "Junior AI Engineer", "loc": "Bengaluru, India", "results": 20},
    {"term": "AI Intern", "loc": "Bengaluru, India", "results": 15},
    {"term": "LLM Developer", "loc": "Bengaluru, India", "results": 15},
    
    # Remote Focus
    {"term": "Generative AI Engineer", "loc": "Remote, India", "results": 15},
    {"term": "Agentic AI Developer", "loc": "Remote, India", "results": 15},
    {"term": "AI Engineer", "loc": "Remote, India", "results": 15}
]


async def process_scraped_batch(df, track_name):
    if df is None or df.empty:
        print(f"[{track_name}] No raw results returned.")
        return 0, 0

    print(f"[{track_name}] Raw jobs retrieved: {len(df)}. Validating link freshness & scoring...")
    verified_count = 0
    rejected_count = 0

    for _, row in df.iterrows():
        title = str(row.get("title", "")).strip()
        company = str(row.get("company", "")).strip()
        location = str(row.get("location", "")).strip()
        job_url = str(row.get("job_url", "")).strip()
        portal = str(row.get("site", "LinkedIn")).capitalize()
        desc = str(row.get("description", "")).strip()
        date_posted = str(row.get("date_posted", "Recently")).strip()

        if not job_url or not title or not company:
            continue

        title_lower = title.lower()
        desc_lower = desc.lower()

        # Filter out senior / manager / non-tech roles
        if any(bad in title_lower for bad in IRRELEVANT_TITLES):
            rejected_count += 1
            continue
        if any(w in title_lower for w in ["senior", "lead", "staff", "principal", "director", "head of", "architect", "manager"]):
            rejected_count += 1
            continue
        if any(w in desc_lower for w in ["5+ years", "6+ years", "7+ years", "8+ years", "10+ years"]):
            rejected_count += 1
            continue

        # Active URL Freshness & Content Validation
        url_check = await check_url_health(job_url, expected_title=title)
        if not url_check["is_active"]:
            # Rejected stale / expired / generic link
            rejected_count += 1
            continue

        # Score the job posting against candidate's profile
        raw_job = {
            "title": title,
            "company": company,
            "location": location,
            "description": desc or title,
            "job_url": job_url,
            "portal": portal,
            "date_posted": date_posted
        }
        score_res = await score_job(raw_job)

        jid = clean_job_id(title, company, job_url)
        record = {
            "job_id": jid,
            "title": title,
            "company": company,
            "location": location,
            "job_url": job_url,
            "portal": portal,
            "description": desc or title,
            "date_posted": date_posted,
            "selection_score": score_res.selection_probability,
            "freshness_score": score_res.freshness_score,
            "experience_fit_score": score_res.experience_fit_score,
            "stack_overlap_score": score_res.stack_overlap_score,
            "friction_score": score_res.friction_score,
            "matching_projects": score_res.matching_projects,
            "tailored_pitch": score_res.tailored_pitch,
            "status": score_res.recommended_status,
            "application_steps_completed": 0
        }
        upsert_job(record)
        verified_count += 1
        print(f"  + Added: [{company}] {title} ({location}) -> Score: {score_res.selection_probability}% [LINK VERIFIED]")

    return verified_count, rejected_count


async def main():
    print("=" * 70)
    print("STARTING FRESH LIVE JOB HARVEST WITH 100% LINK FRESHNESS VERIFICATION")
    print("=" * 70)

    loop = asyncio.get_event_loop()
    total_added = 0
    total_rejected = 0

    for track in SEARCH_TRACKS:
        track_label = f"{track['term']} in {track['loc']}"
        print(f"\n--- Scraping Track: {track_label} ---")
        try:
            # Run jobspy scrape in worker thread
            df = await loop.run_in_executor(
                None,
                lambda t=track: scrape_jobs(
                    site_name=["linkedin"],
                    search_term=t["term"],
                    location=t["loc"],
                    results_wanted=t["results"],
                    hours_old=96,
                    country_indeed="india"
                )
            )
            added, rej = await process_scraped_batch(df, track_label)
            total_added += added
            total_rejected += rej
        except Exception as e:
            print(f"[{track_label}] Scraping warning: {e}")

        await asyncio.sleep(1.0)

    print("\n" + "=" * 70)
    print(f"HARVEST COMPLETED!")
    print(f"Total Fresh Active Jobs Verified & Saved: {total_added}")
    print(f"Total Stale / Expired / Mismatched Rejected: {total_rejected}")
    
    # Final database count
    db = SessionLocal()
    total_in_db = db.query(JobPosting).count()
    db.close()
    print(f"Total Verified Active Jobs in SQLite Ledger: {total_in_db}")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
