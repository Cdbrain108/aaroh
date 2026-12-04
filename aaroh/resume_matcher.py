"""Instant résumé parser and real-time job matcher across continuously updated v2 + legacy ledgers."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from aaroh.ats_adapters import extract_experience_bounds, normalize_work_mode
from aaroh.matching import evaluate_posting, sort_ranked_jobs
from aaroh.models import (
    ApplyUrlVerificationStatus,
    ListingVerificationStatus,
    NormalizedPosting,
    ProfileInput,
)
from aaroh.resume import build_profile_draft_from_resume, extract_resume_text, extract_skills_from_resume
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, stable_hash
from aaroh.storage import AarohLedger


def infer_max_experience_years(resume_text: str) -> float:
    """Estimate candidate experience ceiling from resume text safely (defaults to fresher 1.0)."""
    low = (resume_text or "").lower()
    if any(k in low for k in ("fresher", "2024", "2025", "b.tech", "undergraduate", "intern")) and not re.search(
        r"\b([3-9]|1\d)\+?\s+years?\s+of\s+(?:work\s+)?experience\b", low
    ):
        return 1.5
    m = re.search(r"\b(\d+(?:\.\d+)?)\+?\s+years?\s+of\s+(?:professional\s+|industry\s+|software\s+)?experience\b", low)
    if m:
        return min(20.0, max(1.0, float(m.group(1)) + 1.0))
    return 1.5


def _posting_from_dict(row: dict[str, Any]) -> NormalizedPosting | None:
    url = str(row.get("official_apply_url") or row.get("job_url") or row.get("source_url") or "").strip()
    title = str(row.get("title") or "").strip()
    if not title or not is_public_http_url(url):
        return None
    desc = str(row.get("description") or "")[:8000]
    exp_min = row.get("experience_min_years")
    exp_max = row.get("experience_max_years")
    exp_raw = str(row.get("experience_raw") or "")
    if exp_min is None:
        exp_min, exp_max, q = extract_experience_bounds(f"{title}\n{exp_raw}\n{desc}")
        exp_raw = q or exp_raw
    wm = str(row.get("work_mode") or "unknown")
    if wm not in {"remote", "hybrid", "onsite", "unknown"}:
        wm = normalize_work_mode(wm, str(row.get("location") or ""))
    rs = str(row.get("remote_scope") or "unknown")
    if rs not in {"india", "worldwide", "unknown"}:
        rs = "unknown"
    return NormalizedPosting(
        job_id=str(row["job_id"]),
        source_id=str(row.get("source_id") or "ledger"),
        company_id=str(row.get("company_id") or f"co-{stable_hash(str(row.get('company') or '').lower(), 10)}"),
        company=str(row.get("company") or "Employer")[:120],
        company_domain=str(row.get("company_domain") or extract_registrable_domain(url)),
        title=title[:200],
        location=str(row.get("location") or "")[:160],
        work_mode=wm,  # type: ignore[arg-type]
        remote_scope=rs,  # type: ignore[arg-type]
        experience_min_years=exp_min,
        experience_max_years=exp_max,
        experience_raw=exp_raw,
        description=desc,
        official_apply_url=url,
        source_url=str(row.get("source_url") or canonicalize_url(url)),
        posted_at=row.get("posted_at"),
        posted_at_precision="exact" if row.get("posted_at") else "unknown",
        listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
        apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
        snapshot_completeness="complete" if len(desc) >= 200 else "partial",
        imported=bool(row.get("imported", False)),
    )


def _recent_legacy_rows(legacy_path: Path, limit: int = 120) -> list[dict[str, Any]]:
    if not legacy_path.is_file():
        return []
    conn = sqlite3.connect(legacy_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=6.0)
    conn.row_factory = sqlite3.Row
    try:
        with closing(conn):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
            if not {"job_id", "title", "company", "job_url"} <= cols:
                return []
            sel = [c if c in cols else f"'' AS {c}" for c in ("location", "description", "posted_at", "remote_type", "eligibility_status", "experience_range_raw")]
            where = "COALESCE(eligibility_status, '') != 'INELIGIBLE'" if "eligibility_status" in cols else "1=1"
            order = "COALESCE(selection_score, 0) DESC, id DESC" if "selection_score" in cols and "id" in cols else "rowid DESC"
            rows = conn.execute(f"SELECT job_id, title, company, job_url, {', '.join(sel)} FROM jobs_ledger WHERE {where} ORDER BY {order} LIMIT ?", (limit,)).fetchall()
            return [{**dict(r), "experience_raw": r["experience_range_raw"], "work_mode": normalize_work_mode(str(r["remote_type"] or ""), str(r["location"] or "")), "imported": True} for r in rows]
    except sqlite3.Error:
        return []


def match_uploaded_resume(
    ledger: AarohLedger,
    legacy_path: Path,
    *,
    filename: str,
    file_bytes: bytes,
    persist: bool = False,
    fresher_only: bool = True,
    limit: int = 80,
) -> dict[str, Any]:
    """Parse any uploaded résumé and rank all continuously updated jobs by full-JD similarity."""
    resume_text = extract_resume_text(filename, file_bytes)
    draft = build_profile_draft_from_resume(resume_text)
    skills = list(draft.get("extracted_skills") or extract_skills_from_resume(resume_text))
    roles = list(draft.get("suggested_roles") or ["AI Engineer", "Software Engineer"])
    existing = (ledger.get_profile() or {}).get("profile") or {}

    profile = ProfileInput(
        resume_text=resume_text,
        roles=roles,
        skills=skills,
        locations=list(existing.get("locations") or ["Bengaluru", "Hyderabad", "Pune", "Remote India"]),
        workplace=existing.get("workplace") or "any",
        max_experience_years=infer_max_experience_years(resume_text),
        portfolio_projects=list(existing.get("portfolio_projects") or []) if persist else [],
        boards=list(existing.get("boards") or []),
        seed_domains=list(existing.get("seed_domains") or []),
    )

    if persist:
        from aaroh.legacy_bridge import recompute_all_matches
        saved = ledger.save_profile(profile)
        recompute_all_matches(ledger, profile, saved["profile_version"])

    v2_rows = [r for r in ledger.list_jobs_with_details() if r.get("active")]
    seen_urls: set[str] = set()
    scored_rows: list[dict[str, Any]] = []

    for src_row in [*v2_rows, *_recent_legacy_rows(legacy_path, limit=120)]:
        posting = _posting_from_dict(src_row)
        if posting is None:
            continue
        canon = canonicalize_url(posting.official_apply_url)
        if canon in seen_urls:
            continue
        seen_urls.add(canon)
        bd = evaluate_posting(posting, profile)
        if fresher_only and bd.fresher_fit == "experienced_only":
            continue
        scored_rows.append({
            **src_row,
            "job_id": posting.job_id,
            "title": posting.title,
            "company": posting.company,
            "location": posting.location,
            "work_mode": posting.work_mode,
            "official_apply_url": posting.official_apply_url,
            "source_url": posting.source_url,
            "posted_at": posting.posted_at,
            "active": True,
            "match_score": bd.score,
            "match_eligibility": bd.eligibility.value,
            "known_evidence_coverage": bd.known_evidence_coverage,
            "breakdown": bd.model_dump(mode="json"),
        })

    ranked = sort_ranked_jobs(scored_rows, sort_by="similarity")
    return {
        "detected_profile": {
            "filename": filename,
            "chars": len(resume_text),
            "skills": skills[:25],
            "roles": roles[:8],
            "max_experience_years": profile.max_experience_years,
            "resume_text": resume_text[:12000],
            "persisted": persist,
        },
        "total": len(ranked),
        "items": ranked[:limit],
    }
