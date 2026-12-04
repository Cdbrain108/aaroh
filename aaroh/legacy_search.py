"""Read-only deep-JD search, fresher filtering, and profile similarity ranking over legacy jobs_ledger.sqlite."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from aaroh.ats_adapters import extract_experience_bounds
from aaroh.matching import (
    ENTRY_TITLE_RE,
    SENIOR_TITLE_RE,
    _SIM_SYNONYMS,
    compute_jd_similarity,
    compute_text_similarity,
    extract_jd_highlights,
    prepare_profile_similarity,
    prepare_similarity_source,
)
from aaroh.models import ProfileInput
from aaroh.safety import is_public_http_url, redact_secrets

logger = logging.getLogger("aaroh.legacy_search")

OPTIONAL_LEDGER_COLS = (
    "location", "portal", "selection_score", "matching_projects", "tailored_pitch",
    "missing_skills", "crackability", "status", "eligibility_status", "availability_status",
    "decision_status", "application_status", "remote_type", "visa_sponsorship",
    "track", "posted_at", "date_posted", "first_seen_at", "availability_checked_at",
    "description", "experience_range_raw",
)


def ro_connect(db_path: Path) -> sqlite3.Connection | None:
    """Open a read-only SQLite connection via URI; return None when missing."""
    if not db_path.is_file():
        return None
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def expand_sql_terms(query: str) -> list[str]:
    """Extract search tokens + first-order similarity synonyms for SQL candidate prefiltering."""
    raw = query.strip().lower()
    if not raw:
        return []
    stop = {"and", "the", "for", "with", "jobs", "job", "role", "roles", "in", "at", "of", "to", "a", "an", "or"}
    tokens = [t for t in re.findall(r"[a-z0-9+#.-]{2,}", raw) if t not in stop]
    terms: list[str] = []
    for tok in tokens[:6]:
        if tok not in terms:
            terms.append(tok)
        for syn in _SIM_SYNONYMS.get(tok, ())[:2]:
            if syn not in terms:
                terms.append(syn)
    return terms[:12] if terms else [raw]


def _build_where_sql(
    cols: set[str],
    track: str,
    fresher_only: bool,
    q_tokens: list[str],
) -> tuple[str, list[Any]]:
    """Build SQL WHERE clause and bound parameters from schema-checked column names."""
    c = lambda name, default="": f"COALESCE({name}, '{default}')" if name in cols else f"'{default}'"
    track_clauses = {
        "all": "1=1",
        "bengaluru": f"(lower({c('location')}) LIKE '%bengaluru%' OR lower({c('location')}) LIKE '%bangalore%')",
        "remote_india": f"(lower({c('remote_type')}) = 'remote_india' OR (lower({c('location')}) LIKE '%remote%' AND lower({c('location')}) LIKE '%india%'))",
        "international": f"(lower({c('track')}) = 'international' OR lower({c('remote_type')}) = 'remote_worldwide' OR upper({c('visa_sponsorship')}) = 'YES')",
        "research": f"(lower({c('title')}) LIKE '%research%' OR lower({c('title')}) LIKE '%fellow%' OR lower({c('title')}) LIKE '%scientist%')",
        "govt_project": f"(lower({c('title')}) LIKE '%project associate%' OR lower({c('portal')}) LIKE '%gov%' OR lower({c('company')}) LIKE '%iit%' OR lower({c('company')}) LIKE '%iiit%' OR lower({c('company')}) LIKE '%csir%')",
        "shortlisted": f"(upper({c('decision_status')}) = 'APPROVED' OR upper({c('status')}) = 'READY_TO_APPLY')",
        "applied": f"(upper({c('application_status')}) LIKE 'APPLIED%' OR upper({c('application_status')}) IN ('CONFIRMED_SUBMITTED', 'SELF_REPORTED') OR upper({c('status')}) LIKE 'APPLIED%')",
    }
    parts = [track_clauses.get(track, "1=1")]
    if "eligibility_status" in cols:
        parts.append("COALESCE(eligibility_status, '') != 'INELIGIBLE'")
    if fresher_only:
        parts.append(
            "("
            f"lower({c('title')}) LIKE '%intern%' OR lower({c('title')}) LIKE '%junior%' "
            f"OR lower({c('title')}) LIKE '%associate%' OR lower({c('title')}) LIKE '%fresher%' "
            f"OR lower({c('title')}) LIKE '%graduate%' "
            f"OR (lower({c('title')}) NOT LIKE '%senior%' AND lower({c('title')}) NOT LIKE '%staff%' "
            f"AND lower({c('title')}) NOT LIKE '%principal%' AND lower({c('title')}) NOT LIKE '%director%' "
            f"AND lower({c('title')}) NOT LIKE '%architect%' AND lower({c('title')}) NOT LIKE '%head of%' "
            f"AND lower({c('title')}) NOT LIKE '%manager%' AND lower({c('title')}) NOT LIKE '%lead %')"
            ")"
        )
    params: list[Any] = []
    if q_tokens:
        search_cols = [col for col in ("title", "company", "location", "description", "tailored_pitch", "matching_projects") if col in cols]
        token_clauses: list[str] = []
        for tok in q_tokens:
            like = f"%{tok}%"
            token_clauses.append("(" + " OR ".join(f"lower({col}) LIKE ?" for col in search_cols) + ")")
            params.extend([like] * len(search_cols))
        parts.append("(" + " OR ".join(token_clauses) + ")")
    return " AND ".join(parts), params


def _score_legacy_row(
    row: sqlite3.Row,
    *,
    active_profile: ProfileInput,
    src_vec: tuple[dict[str, float], float],
    q_text: str,
    q_tokens: list[str],
    q_vec: tuple[dict[str, float], float] | None,
    fresher_only: bool,
) -> tuple[tuple[Any, ...], dict[str, Any]] | None:
    """Deep-scan a single legacy row's full JD, apply fresher guard, and compute JD similarity."""
    item = dict(row)
    title = str(item.get("title") or "")
    desc = str(item.get("description") or "")
    exp_raw_hint = str(item.get("experience_range_raw") or "").strip()
    exp_min, _, exp_quote = extract_experience_bounds(f"{title}\n{exp_raw_hint}\n{desc[:6000]}")
    max_exp = float(active_profile.max_experience_years)
    senior_title = bool(SENIOR_TITLE_RE.search(title) and not ENTRY_TITLE_RE.search(title))
    if senior_title or (exp_min is not None and exp_min > max_exp):
        fresher_fit = "experienced_only"
    elif exp_min is not None or ENTRY_TITLE_RE.search(title):
        fresher_fit = "fresher_match"
    else:
        fresher_fit = "undisclosed"

    if fresher_only and fresher_fit == "experienced_only":
        return None

    q_sim = 0.0
    if q_text:
        searchable = f"{title} {item.get('company') or ''} {item.get('location') or ''} {item.get('tailored_pitch') or ''} {item.get('matching_projects') or ''} {desc[:4500]}".lower()
        exact_hit = (q_text.lower() in searchable) or any(tok in searchable for tok in q_tokens)
        q_sim = compute_text_similarity(q_text, title, f"{item.get('company') or ''} {item.get('location') or ''} {desc[:4500]}", precomputed_src=q_vec)
        if not exact_hit and q_sim < 12.0:
            return None

    jd_sim = compute_jd_similarity(active_profile, title, desc[:6000], query=q_text, precomputed_src=src_vec)
    try:
        item["matching_projects"] = json.loads(item.get("matching_projects") or "[]")
    except ValueError:
        item["matching_projects"] = []
    item["similarity_score"] = jd_sim
    if q_text:
        item["query_similarity"] = q_sim
    item["fresher_fit"] = fresher_fit
    item["jd_experience_evidence"] = exp_quote or exp_raw_hint or None
    item["jd_highlights"] = extract_jd_highlights(title, desc, active_profile.skills, limit=4)
    item["description_excerpt"] = redact_secrets(" ".join(desc.split()))[:280]
    item.pop("description", None)
    item.pop("experience_range_raw", None)
    if not is_public_http_url(str(item.get("job_url") or "")):
        item["job_url"] = ""

    sel = float(item.get("selection_score") or 0.0) if isinstance(item.get("selection_score"), (int, float)) else 0.0
    fit_order = {"fresher_match": 0, "undisclosed": 1, "experienced_only": 2}[fresher_fit]
    combined = (q_sim * 1.4 + jd_sim + sel * 0.25) if q_text else (jd_sim + sel * 0.3)
    return (fit_order, -round(combined, 2), -jd_sim, -sel), item


def search_legacy_opportunities(
    legacy_db_path: Path,
    *,
    profile: ProfileInput,
    track: str = "all",
    q: str = "",
    page: int = 1,
    page_size: int = 24,
    fresher_only: bool = True,
    sort: str = "similarity",
) -> dict[str, Any]:
    """Paginated read-only search over legacy jobs_ledger with full-JD similarity & fresher filtering."""
    conn = ro_connect(legacy_db_path)
    if conn is None:
        return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1, "available": False}

    q_text = q.strip()
    q_tokens = expand_sql_terms(q_text)
    candidate_limit = max(240, min(600, max(1, page) * page_size * 4))

    try:
        with closing(conn):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
            if not {"job_id", "title", "company", "job_url"} <= cols:
                return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1, "available": False}
            where_sql, params = _build_where_sql(cols, track, fresher_only, q_tokens)
            optional = [col if col in cols else f"'' AS {col}" for col in OPTIONAL_LEDGER_COLS]
            sql_total = conn.execute(f"SELECT COUNT(*) FROM jobs_ledger WHERE {where_sql}", params).fetchone()[0]
            order_terms: list[str] = []
            if "eligibility_status" in cols:
                order_terms.append("CASE WHEN UPPER(COALESCE(eligibility_status, '')) = 'ELIGIBLE' THEN 0 ELSE 1 END")
            if "selection_score" in cols:
                order_terms.append("COALESCE(selection_score, 0) DESC")
            order_terms.append("id DESC" if "id" in cols else "rowid DESC")
            sql = (
                f"SELECT job_id, title, company, job_url, {', '.join(optional)} FROM jobs_ledger "
                f"WHERE {where_sql} ORDER BY {', '.join(order_terms)} LIMIT ?"
            )
            rows = conn.execute(sql, [*params, candidate_limit]).fetchall()
    except sqlite3.Error as exc:
        logger.warning("Legacy opportunity query error (%s): %s", track, type(exc).__name__)
        return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 1, "available": True, "error": type(exc).__name__}

    src_vec = prepare_profile_similarity(profile, query=q_text)
    q_vec = prepare_similarity_source(q_text) if q_text else None
    scored = [
        entry for row in rows
        if (entry := _score_legacy_row(
            row, active_profile=profile, src_vec=src_vec, q_text=q_text,
            q_tokens=q_tokens, q_vec=q_vec, fresher_only=fresher_only,
        )) is not None
    ]
    if sort == "similarity":
        scored.sort(key=lambda pair: pair[0])
    else:
        scored.sort(key=lambda pair: -(float(pair[1].get("selection_score") or 0.0)))

    items = [item for _, item in scored]
    effective_total = len(items) if (q_text or len(rows) < candidate_limit) else max(len(items), sql_total)
    offset = (max(1, page) - 1) * page_size
    pages = max(1, (effective_total + page_size - 1) // page_size)
    return {
        "items": items[offset : offset + page_size],
        "total": effective_total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "available": True,
        "sort": sort,
        "fresher_only": fresher_only,
    }
