"""
ATS Direct Public API Board Adapter for AutoApply-MCP
=====================================================
Polls official public JSON job boards for AI companies:
- Greenhouse: boards-api.greenhouse.io/v1/boards/<company>/jobs?content=true
- Lever: api.lever.co/v0/postings/<company>?mode=json
- Ashby: api.ashbyhq.com/posting-api/job-board/<name>

Yields verified requisition IDs, official employer apply URLs, and full descriptions.
"""
from __future__ import annotations
import asyncio
import os
import sys
import json
import time
import uuid
import httpx
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from modules.ingest import RawLead, SourceRunReport, normalize_text, clean_url, posting_time
from modules.visa_remote_detector import analyze_visa_and_remote

TARGET_COMPANIES_PATH = os.path.join(BASE_DIR, "config", "target_companies.json")

def load_target_companies() -> List[Dict[str, str]]:
    if os.path.exists(TARGET_COMPANIES_PATH):
        try:
            with open(TARGET_COMPANIES_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("target_ai_companies", [])
        except Exception as e:
            print(f"[ATS Adapter] Error loading target companies: {e}")
    return []

async def fetch_greenhouse_board(company_name: str, token: str) -> List[RawLead]:
    leads: List[RawLead] = []
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                for job in data.get("jobs", []):
                    title = normalize_text(job.get("title"))
                    jid = str(job.get("id"))
                    apply_url = normalize_text(job.get("absolute_url"))
                    content = normalize_text(job.get("content"))
                    loc = normalize_text(job.get("location", {}).get("name")) if isinstance(job.get("location"), dict) else None
                    updated_at_str = job.get("updated_at")

                    if not title or not apply_url:
                        continue

                    # Filter for AI/ML/Python roles
                    t_lower = title.lower()
                    if not any(k in t_lower for k in ["ai", "ml", "machine learning", "agent", "llm", "python", "data scientist", "deep learning", "nlp"]):
                        continue

                    posted_dt = None
                    if updated_at_str:
                        posted_dt = posting_time(updated_at_str)

                    # Assess visa sponsorship and remote availability
                    visa_assessment = analyze_visa_and_remote(title, content or "", loc)

                    leads.append(RawLead(
                        source="ats:greenhouse",
                        source_url=apply_url,
                        title=title,
                        company=company_name,
                        location=loc,
                        remote_type=visa_assessment.remote_type,
                        description=content,
                        posted_at=posted_dt,
                        posted_at_precision="datetime" if posted_dt else "unknown",
                        evidence={
                            "ats": "greenhouse",
                            "requisition_id": jid,
                            "visa_sponsorship": visa_assessment.visa_sponsorship,
                            "visa_evidence": visa_assessment.visa_evidence,
                            "remote_scope": visa_assessment.remote_scope_text
                        },
                        lead_only=bool(not content or len(content) < 200),
                        description_source="ats_api"
                    ))
    except Exception as e:
        print(f"[ATS Adapter] Greenhouse fetch error for {company_name}: {e}")
    return leads

async def fetch_lever_board(company_name: str, token: str) -> List[RawLead]:
    leads: List[RawLead] = []
    url = f"https://api.lever.co/v0/postings/{token}?mode=json"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                postings = resp.json()
                for p in postings:
                    title = normalize_text(p.get("text"))
                    jid = str(p.get("id"))
                    apply_url = normalize_text(p.get("hostedUrl"))
                    desc = normalize_text(p.get("descriptionPlain"))
                    cats = p.get("categories", {})
                    loc = normalize_text(cats.get("location"))
                    created_at_ts = p.get("createdAt")

                    if not title or not apply_url:
                        continue

                    t_lower = title.lower()
                    if not any(k in t_lower for k in ["ai", "ml", "machine learning", "agent", "llm", "python", "data scientist", "deep learning", "nlp"]):
                        continue

                    posted_dt = None
                    if created_at_ts:
                        try:
                            posted_dt = datetime.fromtimestamp(created_at_ts / 1000.0, tz=timezone.utc)
                        except Exception:
                            pass

                    visa_assessment = analyze_visa_and_remote(title, desc or "", loc)

                    leads.append(RawLead(
                        source="ats:lever",
                        source_url=apply_url,
                        title=title,
                        company=company_name,
                        location=loc,
                        remote_type=visa_assessment.remote_type,
                        description=desc,
                        posted_at=posted_dt,
                        posted_at_precision="datetime" if posted_dt else "unknown",
                        evidence={
                            "ats": "lever",
                            "requisition_id": jid,
                            "visa_sponsorship": visa_assessment.visa_sponsorship,
                            "visa_evidence": visa_assessment.visa_evidence,
                            "remote_scope": visa_assessment.remote_scope_text
                        },
                        lead_only=bool(not desc or len(desc) < 200),
                        description_source="ats_api"
                    ))
    except Exception as e:
        print(f"[ATS Adapter] Lever fetch error for {company_name}: {e}")
    return leads

async def poll_all_target_ats_boards() -> Tuple[List[RawLead], SourceRunReport]:
    targets = load_target_companies()
    all_leads: List[RawLead] = []
    run_id = f"ats_boards_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    started_at = time.monotonic()
    report = SourceRunReport(
        run_id=run_id,
        source="ats_boards",
        machine="pc" if sys.platform.startswith("win") else "vm",
        query={"target_companies_count": len(targets)}
    )

    for target in targets:
        c_name = target.get("name", "")
        ats_type = target.get("ats", "").lower()
        token = target.get("board_token", "")

        if ats_type == "greenhouse":
            leads = await fetch_greenhouse_board(c_name, token)
            all_leads.extend(leads)
        elif ats_type == "lever":
            leads = await fetch_lever_board(c_name, token)
            all_leads.extend(leads)
        await asyncio.sleep(0.3)

    report.rows_returned = len(all_leads)
    report.duration_seconds = round(time.monotonic() - started_at, 2)
    return all_leads, report
