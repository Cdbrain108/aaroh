"""Active legacy operation adapters & Firebase CDN snapshot exporter for Aaroh."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from aaroh.legacy_bridge import (
    _file_sig,
    get_legacy_overview,
    get_legacy_walkins,
    invalidate_legacy_caches,
    query_legacy_opportunities,
    sync_legacy_workspace,
)
from aaroh.matching import sort_ranked_jobs
from aaroh.safety import redact_secrets, stable_hash
from aaroh.storage import AarohLedger

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE_PATH = ROOT / "config" / "candidate_profile.json"
DISCOVERY_SOURCES_PATH = ROOT / "db" / "discovery_sources.json"
_NEWS_LOCK = threading.RLock()
_HIRING_NEWS_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


async def run_linkedin_quick_search(
    ledger: AarohLedger,
    legacy_path: Path,
    *,
    role: str = "Associate Generative AI Engineer",
    location: str = "Bengaluru, India",
) -> dict[str, Any]:
    """Run legacy JobSpy LinkedIn scrape, persist to legacy SQLite, and sync into Aaroh v2 similarity view."""
    from modules.job_scout import search_linkedin_jobs_pipeline

    res = await search_linkedin_jobs_pipeline(search_role=role, location=location, results_wanted=12)
    sync = sync_legacy_workspace(ledger, legacy_path, jobs_limit=220) if legacy_path.is_file() else {}
    invalidate_legacy_caches()
    committed = (sync.get("legacy_import") or {}).get("committed_jobs", 0)
    return {"status": "completed", "linkedin": res, "synced_jobs": committed, "counts": sync.get("counts")}


async def run_legacy_links_verification(ledger: AarohLedger, legacy_path: Path) -> dict[str, Any]:
    """Audit active employer/portal links non-destructively and refresh synced v2 ledgers."""
    from modules.url_validator import audit_and_update_job_availability

    res = await audit_and_update_job_availability(concurrency=8)
    sync = sync_legacy_workspace(ledger, legacy_path, jobs_limit=220) if legacy_path.is_file() else {}
    invalidate_legacy_caches()
    committed = (sync.get("legacy_import") or {}).get("committed_jobs", 0)
    return {"status": "completed", "verification": res, "synced_jobs": committed}


def _read_updates_fast(limit: int) -> list[dict[str, Any]]:
    if not DISCOVERY_SOURCES_PATH.is_file():
        return []
    try:
        raw = json.loads(DISCOVERY_SOURCES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    unique: dict[str, dict[str, Any]] = {}
    for row in (raw.get("sources") or {}).values():
        if not isinstance(row, dict):
            continue
        state_val = row.get("state")
        checked_at = row.get("checked_at")
        for item in row.get("updates") or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("url") or item.get("id") or "")
            if key and key not in unique:
                unique[key] = {**item, "source_state": state_val, "source_checked_at": checked_at}
    ordered = sorted(
        unique.values(),
        key=lambda u: str(u.get("published_at") or u.get("observed_at") or ""),
        reverse=True,
    )
    return ordered[:limit]


def get_hiring_news(legacy_path: Path, *, limit: int = 40) -> dict[str, Any]:
    """Return hiring news & ecosystem announcements extracted from legacy discovery feeds (cached)."""
    cache_key = (str(legacy_path), _file_sig(legacy_path), _file_sig(DISCOVERY_SOURCES_PATH)[:2], int(limit))
    now = time.monotonic()
    with _NEWS_LOCK:
        hit = _HIRING_NEWS_CACHE.get(cache_key)
        if hit and (now - hit[0]) < 60.0:
            return dict(hit[1])

    updates = _read_updates_fast(limit)
    telegram_items: list[dict[str, Any]] = []
    if legacy_path.is_file():
        conn = sqlite3.connect(legacy_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=6.0)
        conn.row_factory = sqlite3.Row
        try:
            with closing(conn):
                cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
                if {"job_id", "title", "company", "job_url", "portal"} <= cols:
                    rows = conn.execute(
                        "SELECT job_id, title, company, job_url, location, portal, posted_at, substr(description, 1, 500) AS description "
                        "FROM jobs_ledger WHERE lower(COALESCE(portal,'')) LIKE '%telegram%' "
                        "OR lower(COALESCE(portal,'')) LIKE '%announcement%' "
                        "OR lower(COALESCE(portal,'')) LIKE '%news%' ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                    for r in rows:
                        d = dict(r)
                        d["excerpt"] = redact_secrets(" ".join(str(d.pop("description", "") or "").split()))[:220]
                        telegram_items.append(d)
        except sqlite3.Error:
            pass
    res = {"updates": updates, "announcements": telegram_items, "total": len(updates) + len(telegram_items)}
    with _NEWS_LOCK:
        if len(_HIRING_NEWS_CACHE) >= 16:
            _HIRING_NEWS_CACHE.clear()
        _HIRING_NEWS_CACHE[cache_key] = (now, res)
    return dict(res)


def create_hr_outreach_draft(
    *,
    job_id: str,
    company: str,
    role: str,
    recipient_email: str,
    recruiter_name: str = "Hiring Team",
) -> dict[str, Any]:
    """Build a grounded outreach draft from candidate_profile.json & store in hr_outreach."""
    from db.database import create_hr_outreach

    raw: dict[str, Any] = {}
    if CANDIDATE_PATH.is_file():
        try:
            raw = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    name = str((raw.get("personal_info") or {}).get("full_name") or "Candidate")
    proj = (raw.get("portfolio_projects") or [{}])[0]
    proj_line = f"{proj.get('name')}: {proj.get('impact_summary')}" if proj.get("name") else "hands-on LangGraph, RAG, and FastAPI systems"
    subject = f"Application Inquiry: {role} at {company} — {name}"
    body = (
        f"Hi {recruiter_name},\n\n"
        f"I recently applied / explored the {role} opening at {company}. I am a 2024 B.Tech AI graduate "
        f"with internship experience at Shodh AI & IBM and production builds including {proj_line}.\n\n"
        f"I would welcome a brief conversation if my background aligns with your team.\n\nBest regards,\n{name}"
    )
    record = create_hr_outreach(
        job_id=job_id or f"manual-{stable_hash(company + role, 10)}",
        company=company,
        recruiter_name=recruiter_name,
        recruiter_title="Recruiter / Hiring Team",
        email=recipient_email,
        email_subject=subject,
        email_body=body,
        verification_status="CANDIDATE_DRAFTED",
    )
    return {"status": "draft_saved", "record": record}


def send_hr_outreach_draft(outreach_id: int, *, body_override: str | None = None) -> dict[str, Any]:
    """Send or DRY_RUN-log an existing hr_outreach draft via Gmail SMTP gate."""
    from db.database import get_all_hr_outreach, update_hr_outreach_status
    from modules.hr_outreach import send_cold_email

    records = get_all_hr_outreach()
    rec = next((r for r in records if int(r.get("id") or -1) == int(outreach_id)), None)
    if not rec:
        raise KeyError(f"HR outreach draft {outreach_id} not found.")
    res = send_cold_email(rec["email"], rec["email_subject"], body_override or rec["email_body"])
    if res.get("status") == "SENT":
        update_hr_outreach_status(outreach_id, "SENT")
    return res


def get_combined_dom_logs(ledger: AarohLedger, job_id: str) -> list[dict[str, Any]]:
    """Combine Aaroh telemetry traces and legacy Playwright DOM step logs for a job."""
    v2_events = [e for e in ledger.list_telemetry(limit=100) if (e.get("details") or {}).get("job_id") == job_id]
    legacy_logs: list[dict[str, Any]] = []
    try:
        from db.database import get_dom_logs_for_job
        legacy_logs = get_dom_logs_for_job(job_id) or []
    except Exception:
        legacy_logs = []
    return [*legacy_logs, *v2_events]


def export_firebase_aaroh_snapshot(ledger: AarohLedger, legacy_path: Path, release_dir: Path | None = None) -> dict[str, Any]:
    """Write redacted static snapshot data + Aaroh web UI bundle into firebase_deploy/release/."""
    target = release_dir or (ROOT / "firebase_deploy" / "release")
    data_dir = target / "data"
    web_dst = target / "web"
    data_dir.mkdir(parents=True, exist_ok=True)
    web_dst.mkdir(parents=True, exist_ok=True)

    ranked = sort_ranked_jobs(ledger.list_jobs_with_details_slim(), sort_by="similarity")
    fresher_v2 = [
        j for j in ranked
        if (j.get("breakdown") or {}).get("fresher_fit") != "experienced_only"
    ][:120]
    prof = ledger.get_profile()
    prof_summary = None
    if prof:
        p = dict(prof["profile"])
        p["resume_text"] = redact_secrets(str(p.get("resume_text") or ""))[:600]
        prof_summary = p

    legacy_preview = query_legacy_opportunities(legacy_path, track="all", page=1, page_size=40, fresher_only=True, sort="similarity") if legacy_path.is_file() else {"items": [], "total": 0}
    walkins = get_legacy_walkins(legacy_path) if legacy_path.is_file() else {"items": [], "total": 0}
    overview = get_legacy_overview(legacy_path) if legacy_path.is_file() else {"available": False}

    snapshot = {
        "counts": {
            "total": len(ranked),
            "active": sum(1 for j in ranked if j.get("active")),
            "eligible": sum(1 for j in ranked if j.get("match_eligibility") == "eligible"),
            "review_needed": sum(1 for j in ranked if j.get("match_eligibility") == "review_needed"),
            "shortlisted": sum(1 for j in ranked if j.get("tracker_status") == "shortlisted"),
            "applied": sum(1 for j in ranked if j.get("tracker_status") == "applied"),
            "companies": len(ledger.list_companies()),
            "contacts": len(ledger.list_contacts()),
        },
        "profile": prof_summary,
        "legacy": overview,
        "v2_jobs": fresher_v2,
        "legacy_jobs": legacy_preview.get("items", []),
        "walkins": walkins.get("items", [])[:60],
        "hiring_news": get_hiring_news(legacy_path, limit=30) if legacy_path.is_file() else {"updates": [], "announcements": [], "total": 0},
        "companies": ledger.list_companies()[:50],
    }
    (data_dir / "aaroh_snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    web_src = ROOT / "aaroh" / "web"
    if web_src.is_dir():
        import shutil
        for f in web_src.iterdir():
            if f.is_file():
                shutil.copy2(f, web_dst / f.name)
                if f.name in {"index.html", "404.html", "build.json"}:
                    shutil.copy2(f, target / f.name)
    return {"exported": True, "v2_jobs": len(fresher_v2), "legacy_jobs": len(legacy_preview.get("items", []))}
