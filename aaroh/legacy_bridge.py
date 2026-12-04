"""Bridge between legacy Job_MCP/AutoApply assets and Aaroh Job Research MCP v2."""
from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

logger = logging.getLogger("aaroh.legacy_bridge")
_STAGE_LOCK = threading.Lock()

from aaroh.legacy_search import search_legacy_opportunities
from aaroh.matching import MATCHER_VERSION, POLICY_VERSION, evaluate_posting
from aaroh.models import (
    CompanyLead,
    ContactChannel,
    NormalizedPosting,
    ProfileInput,
    utc_now_iso,
)
from aaroh.resume import extract_resume_text
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, redact_secrets, stable_hash
from aaroh.seeds import BENGALURU_DEFAULT_SEEDS
from aaroh.storage import AarohLedger
from aaroh.workbook import commit_workbook_import, preview_legacy_sqlite_import

ROOT = Path(__file__).resolve().parents[1]
TARGET_COMPANIES_PATH = ROOT / "config" / "target_companies.json"
ORG_ROSTER_PATH = ROOT / "data" / "MASTER_1000_PLUS_AI_TECH_ORGANIZATIONS.csv"
_LEGACY_CACHE_LOCK = threading.RLock()
_LEGACY_OVERVIEW_CACHE: dict[str, tuple[tuple[int, int, int, int], dict[str, Any]]] = {}
_LEGACY_OPP_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_LEGACY_WALKIN_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_ORG_ROSTER_CACHE: dict[str, tuple[tuple[int, int], list[dict[str, Any]]]] = {}


def invalidate_legacy_caches() -> None:
    """Clear all in-memory legacy SQLite and CSV query caches."""
    with _LEGACY_CACHE_LOCK:
        _LEGACY_OVERVIEW_CACHE.clear()
        _LEGACY_OPP_CACHE.clear()
        _LEGACY_WALKIN_CACHE.clear()
        _ORG_ROSTER_CACHE.clear()

BOARD_WEBSITE_HINTS: dict[str, tuple[str, str]] = {
    "gushwork": ("gushwork.ai", "https://www.gushwork.ai/careers"),
    "drivetrain": ("drivetrain.ai", "https://www.drivetrain.ai/careers"),
    "level-ai": ("thelevel.ai", "https://thelevel.ai/careers"),
    "smallest": ("smallest.ai", "https://smallest.ai/careers"),
    "oaknorth": ("oaknorth.com", "https://www.oaknorth.com/careers/"),
    "uptimeai": ("uptimeai.com", "https://www.uptimeai.com/careers"),
    "baseten": ("baseten.co", "https://www.baseten.co/careers/"),
    "deepsetai": ("deepset.ai", "https://www.deepset.ai/careers"),
    "langchain": ("langchain.com", "https://www.langchain.com/careers"),
    "ciroos": ("ciroos.ai", "https://ciroos.ai/careers"),
    "perplexity": ("perplexity.ai", "https://www.perplexity.ai/hub/careers"),
}


def load_env_safely() -> dict[str, Any]:
    """Load root .env without overwriting explicit process environment variables."""
    env_file = ROOT / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)
    return get_env_capabilities()


def get_env_capabilities() -> dict[str, Any]:
    """Return non-secret boolean capability flags reflecting active environment config."""
    dry_run = os.getenv("DRY_RUN", "true").strip().lower() == "true"
    allow_auto_submit = os.getenv("ALLOW_AUTO_SUBMIT", "false").strip().lower() == "true"
    return {
        "tavily_key_configured": bool(os.getenv("TAVILY_API_KEY", "").strip()),
        "firecrawl_key_configured": bool(os.getenv("FIRECRAWL_API_KEY", "").strip()),
        "groq_key_configured": bool((os.getenv("GROQ_API_KEY") or os.getenv("ROUTER_KEY_1") or "").strip()),
        "openai_key_configured": bool(os.getenv("OPENAI_API_KEY", "").strip()),
        "inception_key_configured": bool(os.getenv("INCEPTION_API_KEY", "").strip()),
        "hunter_key_configured": bool(os.getenv("HUNTER_API_KEY", "").strip()),
        "telegram_configured": bool(os.getenv("TG_BOT_TOKEN", "").strip() and os.getenv("TG_CHAT_ID", "").strip()),
        "gmail_smtp_configured": bool(os.getenv("GMAIL_SMTP_USER", "").strip() and os.getenv("GMAIL_SMTP_APP_PASSWORD", "").strip()),
        "dry_run": dry_run,
        "allow_auto_submit": allow_auto_submit,
    }


def load_target_companies() -> list[dict[str, Any]]:
    """Read curated target ATS boards from config/target_companies.json."""
    if not TARGET_COMPANIES_PATH.is_file():
        return []
    raw = json.loads(TARGET_COMPANIES_PATH.read_text(encoding="utf-8-sig"))
    items: list[dict[str, Any]] = []
    for entry in raw.get("target_ai_companies", []):
        ats = str(entry.get("ats") or "").strip().lower()
        slug = str(entry.get("board_token") or "").strip()
        name = str(entry.get("name") or slug).strip()
        if ats in {"greenhouse", "lever", "ashby"} and slug:
            domain, careers_url = BOARD_WEBSITE_HINTS.get(
                slug.lower(),
                (f"{slug.lower()}.ai", _board_public_url(ats, slug)),
            )
            items.append({
                "name": name,
                "ats": ats,
                "board_token": slug,
                "board_key": f"{ats}:{slug}",
                "domain": domain,
                "careers_url": careers_url,
            })
    return items


def _board_public_url(ats: str, slug: str) -> str:
    base = {
        "greenhouse": "https://job-boards.greenhouse.io/",
        "lever": "https://jobs.lever.co/",
        "ashby": "https://jobs.ashbyhq.com/",
    }.get(ats, "https://boards.greenhouse.io/")
    return base + slug


def _clean_projects(raw_projects: list[dict[str, Any]]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for proj in raw_projects[:20]:
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or "").strip()
        if not name:
            continue
        cleaned.append({
            "name": name[:160],
            "tech_stack": str(proj.get("tech_stack") or "")[:400],
            "impact_summary": str(proj.get("impact_summary") or "")[:600],
            "github_url": str(proj.get("github_url") or "")[:300],
        })
    return cleaned


def _extract_legacy_resume_text(raw_profile: dict[str, Any]) -> tuple[str, str]:
    docs = raw_profile.get("documents") or {}
    rel_or_abs = str(docs.get("resume_path") or "config/Resume.pdf")
    candidate_path = Path(rel_or_abs)
    if not candidate_path.is_absolute():
        candidate_path = (ROOT / candidate_path).resolve()
    if candidate_path.is_file():
        try:
            text = extract_resume_text(candidate_path.name, candidate_path.read_bytes())
            return text, candidate_path.name
        except ValueError:
            pass

    lines: list[str] = []
    edu = raw_profile.get("education") or {}
    if edu.get("degree"):
        lines.append(f"Education: {edu['degree']} ({edu.get('year', '')}) - {edu.get('institution', '')}".strip())
    for exp in raw_profile.get("experience") or []:
        lines.append(f"Experience: {exp.get('role', '')} at {exp.get('company', '')} ({exp.get('duration', '')}): {exp.get('highlights', '')}".strip())
    for proj in raw_profile.get("portfolio_projects") or []:
        lines.append(f"Project: {proj.get('name', '')} | Tech: {proj.get('tech_stack', '')} | {proj.get('impact_summary', '')}".strip())
    return "\n".join(l for l in lines if l), ""


def build_original_aaroh_profile(*, extract_pdf: bool = True) -> tuple[ProfileInput, dict[str, Any]]:
    """Build full typed ProfileInput + structured metadata from candidate_profile.json, Resume.pdf, and target_companies.json."""
    from modules.candidate import load_candidate_profile

    original = load_candidate_profile()
    prefs = original.get("career_preferences") or {}
    roles = [str(r).strip() for r in prefs.get("target_roles", []) if isinstance(r, str) and r.strip()][:20]
    skills = [str(s).strip() for s in original.get("core_skills", []) if isinstance(s, str) and s.strip()][:40]
    locations = [str(loc).strip() for loc in prefs.get("preferred_locations", []) if isinstance(loc, str) and loc.strip()] or ["Bengaluru"]
    years = float(prefs.get("years_of_experience") or 1.0)
    expected_ctc_raw = str(prefs.get("expected_ctc_lpa") or "").strip()
    min_pay: float | None = None
    projects = _clean_projects(original.get("portfolio_projects") or [])
    target_companies = load_target_companies()

    boards = list(dict.fromkeys(
        [t["board_key"] for t in target_companies]
        + [s["board"] for s in BENGALURU_DEFAULT_SEEDS if s.get("board")]
    ))[:50]
    seed_domains = list(dict.fromkeys(
        [t["domain"] for t in target_companies if "." in t["domain"]]
        + [s["domain"] for s in BENGALURU_DEFAULT_SEEDS if s.get("domain")]
    ))[:50]

    resume_text, resume_filename = ("", "")
    if extract_pdf:
        resume_text, resume_filename = _extract_legacy_resume_text(original)

    profile = ProfileInput(
        resume_text=resume_text,
        roles=roles,
        skills=skills,
        locations=locations,
        workplace="any",
        min_experience_years=0.0,
        max_experience_years=max(0.5, years),
        lookback_days=7,
        priority_hours=72,
        minimum_pay=min_pay,
        currency="INR",
        boards=boards,
        seed_domains=seed_domains,
        portfolio_projects=projects,
        cloud_resume_explanation_opt_in=False,
    )
    meta = {
        "roles": roles,
        "skills": skills,
        "locations": locations,
        "max_experience_years": profile.max_experience_years,
        "minimum_pay": min_pay,
        "expected_ctc_lpa": expected_ctc_raw,
        "currency": "INR",
        "boards": boards,
        "portfolio_projects": projects,
        "experience": original.get("experience") or [],
        "education": original.get("education") or {},
        "certifications": original.get("certifications") or [],
        "resume_filename": resume_filename,
        "resume_chars": len(resume_text),
        "target_companies_count": len(target_companies),
        "has_resume": bool(resume_text.strip()),
    }
    return profile, meta


def _upsert_target_companies(ledger: AarohLedger, companies: list[dict[str, Any]]) -> int:
    leads = [
        CompanyLead(
            company_id=f"co-{stable_hash(c['domain'], 10)}",
            name=c["name"],
            domain=c["domain"],
            careers_url=c["careers_url"],
            city_tags=["Bengaluru", "India"],
            origin="target_companies",
            source_url=c["careers_url"],
            board_keys=[c["board_key"]],
            verified_at=utc_now_iso(),
            status="approved",
        )
        for c in companies
    ]
    return ledger.upsert_companies_batch(leads)


def _import_employer_contacts(ledger: AarohLedger) -> int:
    try:
        from modules.evidence_discovery import discovery_projection

        raw_contacts = discovery_projection().get("contacts", [])
    except Exception as exc:
        logger.warning("Skipping legacy employer contact import: %s", type(exc).__name__)
        return 0
    channels: list[ContactChannel] = []
    for item in raw_contacts[:100]:
        source_url = str(item.get("source_url") or "").strip()
        observed_at = str(item.get("observed_at") or "").strip()
        email = str(item.get("email") or "").strip()
        linkedin = str(item.get("linkedin") or "").strip()
        val = email or linkedin
        if not val or not is_public_http_url(source_url) or not observed_at:
            continue
        dom = extract_registrable_domain(source_url)
        co_name = str(item.get("company") or dom or "Employer").strip()
        co_id = f"co-{stable_hash(dom or co_name.lower(), 10)}"
        channels.append(
            ContactChannel(
                contact_id=f"ct-{stable_hash(f'{co_id}:{val}', 12)}",
                company_id=co_id,
                channel_type="email" if email else "linkedin",
                channel_value=val,
                provenance="employer_published",
                source_url=canonicalize_url(source_url),
                checked_at=observed_at,
                status="verified",
            )
        )
    if channels:
        ledger.save_contacts(channels)
    return len(channels)


def recompute_all_matches(ledger: AarohLedger, profile: ProfileInput, profile_version: str) -> int:
    """Evaluate all ledger jobs against *profile* and persist MatchBreakdowns in a single SQLite tx."""
    entries: list[dict[str, Any]] = []
    for row in ledger.list_jobs_with_details():
        posting = NormalizedPosting(
            job_id=row["job_id"],
            source_id=row["source_id"],
            company_id=row["company_id"],
            company=row["company"],
            company_domain=row["company_domain"],
            title=row["title"],
            location=row["location"],
            work_mode=row["work_mode"],
            remote_scope=row["remote_scope"],
            description=row["description"],
            official_apply_url=row["official_apply_url"],
            source_url=row["source_url"],
            requisition_id=row["requisition_id"],
            posted_at=row["posted_at"],
            posted_at_precision=row["posted_at_precision"],
            pay_min=row["pay_min"],
            pay_max=row["pay_max"],
            pay_currency=row["pay_currency"],
            pay_period=row["pay_period"],
            experience_min_years=row["experience_min_years"],
            experience_max_years=row["experience_max_years"],
            experience_raw=row["experience_raw"],
            listing_verification=row["listing_verification"],
            apply_url_verification=row["apply_url_verification"],
            snapshot_completeness=row["snapshot_completeness"],
            imported=row["imported"],
            is_synthetic=row["is_synthetic"],
            quotes=row.get("quotes") or [],
        )
        breakdown = evaluate_posting(posting, profile)
        entries.append({
            "job_id": posting.job_id,
            "content_hash": row["content_hash"],
            "profile_version": profile_version,
            "policy_version": POLICY_VERSION,
            "matcher_version": MATCHER_VERSION,
            "breakdown": breakdown,
        })
    ledger.save_matches_batch(entries)
    return len(entries)


def sync_legacy_workspace(
    ledger: AarohLedger,
    legacy_db_path: Path,
    *,
    jobs_limit: int = 120,
) -> dict[str, Any]:
    """One-click sync: loads original profile + Resume.pdf + 11 AI ATS boards + top legacy jobs + verified contacts."""
    profile, meta = build_original_aaroh_profile(extract_pdf=True)
    saved = ledger.save_profile(profile)
    targets = load_target_companies()
    companies_added = _upsert_target_companies(ledger, targets)
    contacts_added = _import_employer_contacts(ledger)

    import_result: dict[str, Any] = {"committed_jobs": 0, "committed_statuses": 0, "total_source_rows": 0}
    if legacy_db_path.is_file():
        preview = preview_legacy_sqlite_import(ledger, legacy_db_path, limit=jobs_limit)
        committed = commit_workbook_import(ledger, preview)
        import_result = {
            **committed,
            "total_source_rows": preview.get("total_source_rows", 0),
            "conflicts": len(preview.get("conflicts", [])),
        }

    recompute_all_matches(ledger, profile, saved["profile_version"])

    return {
        "profile_version": saved["profile_version"],
        "meta": meta,
        "target_companies_synced": companies_added,
        "contacts_synced": contacts_added,
        "legacy_import": import_result,
    }


def _ro_connect(sqlite_path: Path) -> sqlite3.Connection | None:
    if not sqlite_path.is_file():
        return None
    conn = sqlite3.connect(sqlite_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA cache_size = -16000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    return conn


def _file_sig(p: Path) -> tuple[int, int, int, int]:
    try:
        st = p.stat()
        wal = p.with_name(p.name + "-wal")
        wst = wal.stat() if wal.is_file() else None
        return (
            int(st.st_mtime_ns),
            int(st.st_size),
            int(wst.st_mtime_ns) if wst else 0,
            int(wst.st_size) if wst else 0,
        )
    except OSError:
        return (0, 0, 0, 0)


def get_legacy_overview(legacy_db_path: Path) -> dict[str, Any]:
    """Read-only summary statistics from legacy jobs_ledger.sqlite and CSV catalog (memory + sidecar cached)."""
    cache_key = str(legacy_db_path.resolve()) if legacy_db_path.exists() else str(legacy_db_path)
    db_sig = _file_sig(legacy_db_path)
    csv_sig = _file_sig(ORG_ROSTER_PATH)
    tgt_sig = _file_sig(TARGET_COMPANIES_PATH)
    sig = (db_sig[0] ^ db_sig[2], db_sig[1] + db_sig[3], csv_sig[0], tgt_sig[0])
    with _LEGACY_CACHE_LOCK:
        cached = _LEGACY_OVERVIEW_CACHE.get(cache_key)
        if cached and cached[0] == sig:
            return dict(cached[1])

    sidecar = legacy_db_path.with_name("legacy_overview_cache.json") if legacy_db_path.is_file() else None
    if sidecar and sidecar.is_file():
        try:
            saved = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and tuple(saved.get("sig") or ()) == sig and isinstance(saved.get("data"), dict):
                with _LEGACY_CACHE_LOCK:
                    _LEGACY_OVERVIEW_CACHE[cache_key] = (sig, dict(saved["data"]))
                return dict(saved["data"])
        except (OSError, ValueError, TypeError):
            pass

    org_count = 0
    if ORG_ROSTER_PATH.is_file():
        with ORG_ROSTER_PATH.open(encoding="utf-8-sig", newline="") as handle:
            org_count = sum(1 for _ in csv.reader(handle)) - 1

    base: dict[str, Any] = {
        "available": legacy_db_path.is_file(),
        "total_jobs": 0,
        "remote_india": 0,
        "international": 0,
        "research_fellowship": 0,
        "govt_projects": 0,
        "applied_count": 0,
        "approved_count": 0,
        "walkin_count": 0,
        "hr_outreach_count": 0,
        "sessions_count": 0,
        "organizations_roster_count": max(0, org_count),
        "target_companies_count": len(load_target_companies()),
    }
    conn = _ro_connect(legacy_db_path)
    if conn is None:
        return base
    try:
        with closing(conn):
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "jobs_ledger" in tables:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
                base["total_jobs"] = conn.execute("SELECT COUNT(*) FROM jobs_ledger").fetchone()[0]
                loc_expr = "lower(COALESCE(location, ''))" if "location" in cols else "''"
                title_expr = "lower(COALESCE(title, ''))" if "title" in cols else "''"
                comp_expr = "lower(COALESCE(company, ''))" if "company" in cols else "''"
                portal_expr = "lower(COALESCE(portal, ''))" if "portal" in cols else "''"
                rem_expr = "lower(COALESCE(remote_type, ''))" if "remote_type" in cols else "''"
                track_expr = "lower(COALESCE(track, ''))" if "track" in cols else "''"
                visa_expr = "upper(COALESCE(visa_sponsorship, ''))" if "visa_sponsorship" in cols else "''"
                app_expr = "upper(COALESCE(application_status, ''))" if "application_status" in cols else "''"
                stat_expr = "upper(COALESCE(status, ''))" if "status" in cols else "''"
                dec_expr = "upper(COALESCE(decision_status, ''))" if "decision_status" in cols else "''"
                row = conn.execute(
                    f"""
                    SELECT
                      SUM(CASE WHEN {rem_expr} = 'remote_india' OR ({loc_expr} LIKE '%remote%' AND {loc_expr} LIKE '%india%') THEN 1 ELSE 0 END) AS remote_india,
                      SUM(CASE WHEN {track_expr} = 'international' OR {rem_expr} = 'remote_worldwide' OR {visa_expr} = 'YES' THEN 1 ELSE 0 END) AS international,
                      SUM(CASE WHEN {title_expr} LIKE '%research%' OR {title_expr} LIKE '%fellow%' OR {title_expr} LIKE '%scientist%' THEN 1 ELSE 0 END) AS research_fellowship,
                      SUM(CASE WHEN {title_expr} LIKE '%project associate%' OR {portal_expr} LIKE '%gov%' OR {comp_expr} LIKE '%iit%' OR {comp_expr} LIKE '%iiit%' OR {comp_expr} LIKE '%csir%' THEN 1 ELSE 0 END) AS govt_projects,
                      SUM(CASE WHEN {app_expr} LIKE 'APPLIED%' OR {app_expr} = 'CONFIRMED_SUBMITTED' OR {app_expr} = 'SELF_REPORTED' OR {stat_expr} LIKE 'APPLIED%' THEN 1 ELSE 0 END) AS applied_count,
                      SUM(CASE WHEN {dec_expr} = 'APPROVED' THEN 1 ELSE 0 END) AS approved_count
                    FROM jobs_ledger
                    """
                ).fetchone()
                for k in ("remote_india", "international", "research_fellowship", "govt_projects", "applied_count", "approved_count"):
                    base[k] = int(row[k] or 0)
            if "hr_outreach" in tables:
                base["hr_outreach_count"] = conn.execute("SELECT COUNT(*) FROM hr_outreach").fetchone()[0]
            if "application_sessions" in tables:
                base["sessions_count"] = conn.execute("SELECT COUNT(*) FROM application_sessions").fetchone()[0]
    except sqlite3.Error as exc:
        logger.warning("Failed reading legacy SQLite overview: %s", type(exc).__name__)

    walkins = get_legacy_walkins(legacy_db_path)
    base["walkin_count"] = walkins.get("total", 0)
    with _LEGACY_CACHE_LOCK:
        _LEGACY_OVERVIEW_CACHE[cache_key] = (sig, dict(base))
    if sidecar:
        try:
            tmp = sidecar.with_suffix(".tmp")
            tmp.write_text(json.dumps({"sig": list(sig), "data": base}), encoding="utf-8")
            tmp.replace(sidecar)
        except OSError:
            pass
    return base


def get_legacy_walkins(
    legacy_db_path: Path,
    *,
    city: str = "",
    query: str = "",
    verified_only: bool = False,
) -> dict[str, Any]:
    """Read-only walk-in drives lookup backed by modules.walkin_scout (stat-cached)."""
    if not legacy_db_path.is_file():
        return {"items": [], "total": 0, "stats": {"total_drives": 0, "active_verified": 0, "needs_review": 0}, "available": False}
    key = (str(legacy_db_path.resolve()), _file_sig(legacy_db_path), city.strip().lower(), query.strip().lower(), bool(verified_only))
    now = time.monotonic()
    with _LEGACY_CACHE_LOCK:
        hit = _LEGACY_WALKIN_CACHE.get(key)
        if hit and (now - hit[0]) < 30.0:
            return dict(hit[1])
    from modules.walkin_scout import get_all_walkin_drives, get_walkin_statistics

    try:
        items = get_all_walkin_drives(city=city, query=query, verified_only=verified_only, db_path=str(legacy_db_path))
        stats = get_walkin_statistics(db_path=str(legacy_db_path))
    except sqlite3.Error:
        return {"items": [], "total": 0, "stats": {}, "available": False}
    res = {"items": items, "total": len(items), "stats": stats, "available": True}
    with _LEGACY_CACHE_LOCK:
        if len(_LEGACY_WALKIN_CACHE) >= 32:
            _LEGACY_WALKIN_CACHE.clear()
        _LEGACY_WALKIN_CACHE[key] = (now, res)
    return dict(res)


def query_legacy_opportunities(
    legacy_db_path: Path,
    *,
    track: str = "all",
    q: str = "",
    page: int = 1,
    page_size: int = 24,
    fresher_only: bool = True,
    sort: str = "similarity",
    profile: ProfileInput | None = None,
) -> dict[str, Any]:
    """Paginated read-only query over legacy jobs_ledger with full-JD similarity & caching."""
    active_profile = profile or build_original_aaroh_profile(extract_pdf=False)[0]
    prof_sig = stable_hash(json.dumps({"r": active_profile.roles, "s": active_profile.skills, "e": active_profile.max_experience_years, "l": active_profile.locations}, sort_keys=True), 12)
    key = (str(legacy_db_path), _file_sig(legacy_db_path), prof_sig, track, q.strip().lower(), page, page_size, fresher_only, sort)
    now = time.monotonic()
    with _LEGACY_CACHE_LOCK:
        hit = _LEGACY_OPP_CACHE.get(key)
        if hit and (now - hit[0]) < 60.0:
            return dict(hit[1])
    res = search_legacy_opportunities(
        legacy_db_path,
        profile=active_profile,
        track=track,
        q=q,
        page=page,
        page_size=page_size,
        fresher_only=fresher_only,
        sort=sort,
    )
    with _LEGACY_CACHE_LOCK:
        if len(_LEGACY_OPP_CACHE) >= 48:
            _LEGACY_OPP_CACHE.clear()
        _LEGACY_OPP_CACHE[key] = (now, res)
    return dict(res)


def get_fast_legacy_feed_preview(legacy_db_path: Path, *, limit: int = 24, profile: ProfileInput | None = None) -> dict[str, Any]:
    """Fast bounded legacy preview for /api/public/feed avoiding full-table scoring lag on cold cache."""
    if not legacy_db_path.is_file():
        return {"items": [], "total": 0}
    conn = _ro_connect(legacy_db_path)
    if conn is None:
        return {"items": [], "total": 0}
    try:
        with closing(conn):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
            if not {"job_id", "title", "company", "job_url"} <= cols:
                return {"items": [], "total": 0}
            sel = [c if c in cols else f"'' AS {c}" for c in ("location", "portal", "selection_score", "matching_projects", "tailored_pitch", "eligibility_status", "availability_status", "remote_type", "posted_at", "first_seen_at", "availability_checked_at", "substr(description, 1, 500) AS description", "experience_range_raw")]
            where = "COALESCE(eligibility_status, '') != 'INELIGIBLE'" if "eligibility_status" in cols else "1=1"
            order = "COALESCE(selection_score, 0) DESC, id DESC" if "selection_score" in cols and "id" in cols else "rowid DESC"
            rows = conn.execute(f"SELECT job_id, title, company, job_url, {', '.join(sel)} FROM jobs_ledger WHERE {where} ORDER BY {order} LIMIT ?", (max(24, limit * 2),)).fetchall()
    except sqlite3.Error:
        return {"items": [], "total": 0}
    from aaroh.matching import ENTRY_TITLE_RE, SENIOR_TITLE_RE, compute_text_similarity, prepare_profile_similarity
    prof = profile or build_original_aaroh_profile(extract_pdf=False)[0]
    src_vec = prepare_profile_similarity(prof)
    items: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        title = str(d.get("title") or "")
        if SENIOR_TITLE_RE.search(title) and not ENTRY_TITLE_RE.search(title):
            continue
        desc = str(d.pop("description", "") or "")
        d["description_excerpt"] = redact_secrets(" ".join(desc.split()))[:240]
        try:
            d["matching_projects"] = json.loads(d.get("matching_projects") or "[]")
        except ValueError:
            d["matching_projects"] = []
        d["similarity_score"] = compute_text_similarity("", title, desc[:400], precomputed_src=src_vec)
        d["fresher_fit"] = "fresher_match" if ENTRY_TITLE_RE.search(title) else "undisclosed"
        items.append(d)
        if len(items) >= limit:
            break
    return {"items": items, "total": len(items)}


def load_organizations_roster(
    *,
    q: str = "",
    city: str = "",
    limit: int = 60,
    offset: int = 0,
) -> dict[str, Any]:
    """Load searchable MASTER_1000_PLUS_AI_TECH_ORGANIZATIONS roster alongside verified target_companies."""
    targets = load_target_companies()
    all_rows: list[dict[str, Any]] = []
    if ORG_ROSTER_PATH.is_file():
        sig = _file_sig(ORG_ROSTER_PATH)[:2]
        cache_key = str(ORG_ROSTER_PATH)
        with _LEGACY_CACHE_LOCK:
            cached = _ORG_ROSTER_CACHE.get(cache_key)
        if cached and cached[0] == sig:
            all_rows = cached[1]
        else:
            with ORG_ROSTER_PATH.open(encoding="utf-8-sig", newline="") as handle:
                for rec in csv.DictReader(handle):
                    link = str(rec.get("application_link") or "").strip()
                    all_rows.append({
                        "company_name": str(rec.get("company_name") or "").strip(),
                        "corporate_domain": str(rec.get("corporate_domain") or "").strip(),
                        "primary_city": str(rec.get("primary_city") or "").strip(),
                        "tech_hub_cluster": str(rec.get("tech_hub_cluster") or "").strip(),
                        "hiring_portal": str(rec.get("hiring_portal") or "").strip(),
                        "verified_active_role": str(rec.get("verified_active_role") or "").strip(),
                        "application_link": link if is_public_http_url(link) else "",
                        "directory_email": str(rec.get("careers_email") or "").strip(),
                        "email_provenance": "legacy_directory_template",
                    })
            with _LEGACY_CACHE_LOCK:
                _ORG_ROSTER_CACHE[cache_key] = (sig, all_rows)

    q_low = q.strip().lower()
    c_low = city.strip().lower()
    rows = [
        r for r in all_rows
        if (not q_low or q_low in f"{r['company_name']} {r['corporate_domain']} {r['verified_active_role']} {r['primary_city']}".lower())
        and (not c_low or c_low in r["primary_city"].lower())
    ]
    total = len(rows)
    return {
        "items": rows[offset : offset + limit],
        "total": total,
        "offset": offset,
        "limit": limit,
        "target_companies": targets,
    }


def get_legacy_hr_outreach(legacy_db_path: Path, *, limit: int = 100) -> dict[str, Any]:
    """Read-only view of legacy hr_outreach drafts/records."""
    caps = get_env_capabilities()
    conn = _ro_connect(legacy_db_path)
    if conn is None:
        return {"items": [], "total": 0, "dry_run": caps["dry_run"], "available": False}
    try:
        with closing(conn):
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "hr_outreach" not in tables:
                return {"items": [], "total": 0, "dry_run": caps["dry_run"], "available": True}
            rows = conn.execute("SELECT * FROM hr_outreach ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            items = [{k: row[k] for k in row.keys()} for row in rows]
            return {"items": items, "total": len(items), "dry_run": caps["dry_run"], "available": True}
    except sqlite3.Error:
        return {"items": [], "total": 0, "dry_run": caps["dry_run"], "available": False}


def get_legacy_sessions(legacy_db_path: Path, *, limit: int = 50) -> dict[str, Any]:
    """Read-only view of Chrome browser staging sessions from legacy SQLite."""
    caps = get_env_capabilities()
    conn = _ro_connect(legacy_db_path)
    if conn is None:
        return {"items": [], "total": 0, "allow_auto_submit": caps["allow_auto_submit"], "available": False}
    try:
        with closing(conn):
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "application_sessions" not in tables:
                return {"items": [], "total": 0, "allow_auto_submit": caps["allow_auto_submit"], "available": True}
            rows = conn.execute(
                """
                SELECT s.*, j.title, j.company, j.job_url
                FROM application_sessions s
                LEFT JOIN jobs_ledger j ON j.job_id = s.job_id
                ORDER BY s.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            items: list[dict[str, Any]] = []
            for row in rows:
                rec = dict(row)
                try:
                    rec["events"] = json.loads(rec.pop("event_log", "[]") or "[]")
                except ValueError:
                    rec["events"] = []
                items.append(rec)
            return {
                "items": items,
                "total": len(items),
                "allow_auto_submit": caps["allow_auto_submit"],
                "available": True,
            }
    except sqlite3.Error:
        return {"items": [], "total": 0, "allow_auto_submit": caps["allow_auto_submit"], "available": False}


def stage_job_in_chrome_queue(job_id: str, legacy_db_path: Path) -> dict[str, Any]:
    """Human-gated Chrome form staging queue entry (never auto-submits)."""
    if os.getenv("ALLOW_AUTO_SUBMIT", "false").strip().lower() == "true":
        raise PermissionError("Refusing action: ALLOW_AUTO_SUBMIT must remain false.")
    if not legacy_db_path.is_file():
        raise FileNotFoundError("Legacy SQLite ledger not found for Chrome staging.")

    from db import database as db_mod
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    with _STAGE_LOCK:
        resolved_target = str(legacy_db_path.resolve())
        resolved_current = str(Path(db_mod.DB_PATH).resolve())
        if resolved_target != resolved_current:
            tmp_engine = create_engine(
                f"sqlite:///{resolved_target}",
                connect_args={"check_same_thread": False, "timeout": 30},
            )

            @event.listens_for(tmp_engine, "connect")
            def _tmp_pragmas(dbapi_connection, _record):
                cur = dbapi_connection.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=30000")
                cur.close()

            orig_engine, orig_session = db_mod.engine, db_mod.SessionLocal
            db_mod.engine = tmp_engine
            db_mod.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=tmp_engine)
            try:
                sess = db_mod.enqueue_application_session(job_id)
            finally:
                db_mod.engine = orig_engine
                db_mod.SessionLocal = orig_session
                tmp_engine.dispose()
        else:
            sess = db_mod.enqueue_application_session(job_id)
        return {"status": "queued", "session": sess, "allow_auto_submit": False}


async def send_telegram_digest(ledger: AarohLedger, legacy_db_path: Path) -> dict[str, Any]:
    """Send or dry-run preview a non-PII workspace digest via Telegram Bot."""
    from aaroh.matching import sort_ranked_jobs
    from modules.telegram_bot import send_telegram_message

    jobs = sort_ranked_jobs(ledger.list_jobs_with_details_slim(desc_limit=160), sort_by="similarity")
    active = [j for j in jobs if j.get("active")]
    eligible = sum(1 for j in active if j.get("match_eligibility") == "eligible")
    verified_open = sum(1 for j in active if j.get("listing_verification") == "verified_open")
    shortlisted = sum(1 for j in active if j.get("tracker_status") == "shortlisted")
    walkins = get_legacy_walkins(legacy_db_path)
    lines = [
        "*Aaroh AI Job Digest & Verification Update*",
        "",
        f"- Active Tracked Roles: `{len(active)}` (Verified Open: `{verified_open}`)",
        f"- Verified Eligible: `{eligible}` · Shortlisted: `{shortlisted}` · Walk-Ins: `{walkins.get('total', 0)}`",
        "",
        "*Top Fresher AI Matches:*",
    ]
    for j in [x for x in active if (x.get("breakdown") or {}).get("fresher_fit") != "experienced_only"][:3]:
        sim = round(float((j.get("breakdown") or {}).get("similarity_score") or 0.0))
        url = str(j.get("official_apply_url") or "")
        lines.append(f"- *{j.get('title')}* @ {j.get('company')} ({sim}% sim)\n  {url}")
    lines.append("\nOpen Dashboard: https://autoapply-jobs.web.app")
    return await send_telegram_message("\n".join(lines))
