"""
Naukri Job Discovery Adapter for AutoApply-MCP
==============================================
Extracts authentic, structured job requisitions directly from Naukri using python-jobspy.
Captures:
- Native Requisition ID (nk-...)
- Full Requisition Description (via fetch_description=True)
- Structured Experience Range (e.g. '0-1 Yrs', '0-2 Yrs', 'Fresher')
- Real Salary Range (min/max/currency)
- Work authorization / remote mode (Remote, Hybrid, Work from office)
- Recruiter contact email when available
"""
from __future__ import annotations
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from modules.ingest import RawLead, SourceRunReport, normalize_text, clean_url, posting_time

NAUKRI_TARGET_TRACKS = [
    {"term": "Generative AI Fresher", "loc": "India"},
    {"term": "AI Intern", "loc": "India"},
    {"term": "Junior AI Engineer", "loc": "Hyderabad"},
    {"term": "Junior Generative AI Engineer", "loc": "Bengaluru"},
    {"term": "LLM Developer Fresher", "loc": "India"}
]

async def scrape_naukri_jobs(
    search_term: str = "Generative AI Fresher",
    location: str = "India",
    results_wanted: int = 10,
    hours_old: int = 72
) -> Tuple[List[RawLead], SourceRunReport]:
    """
    Primary Naukri scraper fetching complete job requisitions with full descriptions.
    """
    leads: List[RawLead] = []
    run_id = f"naukri_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    started_at = time.monotonic()
    report = SourceRunReport(
        run_id=run_id,
        source="jobspy:naukri",
        machine="pc" if sys.platform.startswith("win") else "vm",
        query={
            "search_term": search_term,
            "location": location,
            "results_wanted": results_wanted,
            "hours_old": hours_old
        }
    )

    try:
        from jobspy import scrape_jobs
        loop = asyncio.get_event_loop()
        df = await loop.run_in_executor(
            None,
            lambda: scrape_jobs(
                site_name=['naukri'],
                search_term=search_term,
                location=location,
                results_wanted=results_wanted,
                hours_old=hours_old,
                country_indeed='india',
                fetch_description=True,
                verbose=0
            )
        )

        if df is not None and not df.empty:
            report.rows_returned = len(df)
            for _, row in df.iterrows():
                t = normalize_text(row.get("title"))
                c = normalize_text(row.get("company"))
                loc = normalize_text(row.get("location")) or location
                raw_u = normalize_text(row.get("job_url"))
                desc = normalize_text(row.get("description"))
                raw_date = row.get("date_posted")
                exp_range = normalize_text(getattr(row, "experience_range", None))
                native_id = normalize_text(row.get("id"))

                if not raw_u or not t:
                    continue

                posted_dt = None
                precision = "unknown"
                if raw_date is not None:
                    try:
                        posted_dt = posting_time(raw_date)
                        precision = "date" if hasattr(raw_date, "strftime") else "datetime"
                    except Exception:
                        pass

                is_remote_flag = bool(row.get("is_remote", False))
                wfh_type = normalize_text(row.get("work_from_home_type"))
                remote_scope = "remote" if is_remote_flag or (wfh_type and "remote" in wfh_type.lower()) else ("hybrid" if wfh_type and "hybrid" in wfh_type.lower() else "onsite")

                evidence = {
                    "native_id": native_id,
                    "experience_range": exp_range,
                    "min_amount": row.get("min_amount") if row.get("min_amount") and not (isinstance(row.get("min_amount"), float) and row.get("min_amount") != row.get("min_amount")) else None,
                    "max_amount": row.get("max_amount") if row.get("max_amount") and not (isinstance(row.get("max_amount"), float) and row.get("max_amount") != row.get("max_amount")) else None,
                    "currency": normalize_text(row.get("currency")),
                    "emails": normalize_text(row.get("emails")),
                    "key_skills": normalize_text(row.get("skills")),
                    "work_from_home_type": wfh_type
                }

                leads.append(RawLead(
                    source="naukri",
                    source_url=raw_u,
                    title=t,
                    company=c or "Company on Naukri",
                    location=loc,
                    country="India",
                    remote_type=remote_scope,
                    description=desc,
                    posted_at=posted_dt,
                    posted_at_precision=precision,
                    raw_snippet=None,
                    evidence=evidence,
                    lead_only=bool(not desc or len(desc) < 200),
                    description_source="jobspy",
                    experience_range_raw=exp_range
                ))
    except Exception as e:
        report.error_text = str(e)
        report.http_errors_count = 1
        print(f"[Naukri Adapter Warning]: {e}")

    report.duration_seconds = round(time.monotonic() - started_at, 2)
    return leads, report


async def run_naukri_full_track(results_per_track: int = 5) -> Tuple[List[RawLead], List[SourceRunReport]]:
    """
    Runs multi-query Naukri search across Fresher / Early Career AI tracks.
    """
    all_leads: List[RawLead] = []
    all_reports: List[SourceRunReport] = []

    for track in NAUKRI_TARGET_TRACKS:
        leads, rep = await scrape_naukri_jobs(
            search_term=track["term"],
            location=track["loc"],
            results_wanted=results_per_track,
            hours_old=72
        )
        all_leads.extend(leads)
        all_reports.append(rep)
        await asyncio.sleep(0.3)

    return all_leads, all_reports
