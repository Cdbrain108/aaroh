"""Career research chat over Aaroh's two ledgers and user-selected sources."""
from __future__ import annotations

import asyncio
import csv
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from aaroh.ats_adapters import extract_experience_bounds, normalize_work_mode, parse_board
from aaroh.career_crawl import MAX_SITES, crawl_site, manual_portal, public_site
from aaroh.matching import (
    ENTRY_TITLE_RE,
    MATCHER_VERSION,
    POLICY_VERSION,
    SENIOR_TITLE_RE,
    compute_jd_similarity,
    compute_text_similarity,
    evaluate_posting,
    extract_jd_highlights,
    prepare_profile_similarity,
    prepare_similarity_source,
)
from aaroh.models import (
    ApplyUrlVerificationStatus,
    ListingVerificationStatus,
    NormalizedPosting,
    ProfileInput,
    TrackerStatus,
)
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, redact_secrets, stable_hash
from aaroh.seeds import BENGALURU_DEFAULT_SEEDS
from aaroh.storage import AarohLedger
from modules.evidence_discovery import configured_sources

_LEGACY_JOBS_CACHE: dict[str, tuple[tuple[int, int], list[dict]]] = {}
_STATIC_SOURCES_CACHE: dict[str, list[dict]] = {}

ROOT = Path(__file__).resolve().parents[1]
PORTALS = [
    ("LinkedIn Jobs", "https://www.linkedin.com/jobs/"), ("Naukri", "https://www.naukri.com/"),
    ("Indeed", "https://in.indeed.com/"), ("Wellfound", "https://wellfound.com/jobs"),
    ("Foundit", "https://www.foundit.in/"), ("Cutshort", "https://cutshort.io/jobs"),
    ("Instahyre", "https://www.instahyre.com/"),
]
HANDOFF_SOURCES = [
    ("Startup India", "https://www.startupindia.gov.in/content/sih/en/search.html", "ecosystem"),
    ("Y Combinator", "https://www.ycombinator.com/companies", "ecosystem"),
    ("Peak XV", "https://www.peakxv.com/our-companies/", "ecosystem"),
    ("Accel", "https://www.accel.com/companies", "ecosystem"),
    ("T-Hub", "https://www.t-hub.co/startups/", "ecosystem"),
    ("Himalayas", "https://himalayas.app/jobs", "job feed"),
    ("First Monday", "https://github.com/firstmonday-ai/first-monday-mcp", "provider"),
    ("WhatJobs MCP", "https://mcp.whatjobs.com/docs", "provider"),
    ("Jobvetta", "https://www.jobvetta.com/docs", "provider"),
    ("Jobo", "https://jobo.world/docs/connectors/mcp", "provider"),
    ("Adzuna", "https://developer.adzuna.com/docs/search", "provider"),
]
BOARD_URLS = {
    "greenhouse": "https://job-boards.greenhouse.io/", "lever": "https://jobs.lever.co/",
    "lever-eu": "https://jobs.eu.lever.co/", "ashby": "https://jobs.ashbyhq.com/",
}
LOCATIONS = {
    "bengaluru": ("bengaluru", "bangalore"), "hyderabad": ("hyderabad",),
    "pune": ("pune",), "mumbai": ("mumbai",), "chennai": ("chennai",),
    "delhi": ("delhi", "ncr", "gurugram", "gurgaon", "noida"), "india": ("india",),
    "remote": ("remote",), "hybrid": ("hybrid",), "onsite": ("onsite", "on site"),
}
STOP = set("""a an about am and any are at apply applied available based best can career careers check company
compare could details do does evidence find first fit for found fresh fresher graduate good hiring how i in
is it job jobs junior last latest list look looking may me match matches my new of on one only open
opening openings or please posting postings recent recommend research role roles saved scan search
same show shortlisted site sites skills skipped strongest suggest tell that the their them there these they this those to top
up under maximum max verified was week were what which why within with work would year years you your""".split())
ROLE_ALIASES = {
    "ai": ("ai", "artificial intelligence", "machine learning", "ml", "genai", "generative ai", "llm"),
    "ml": ("ml", "machine learning"),
    "genai": ("genai", "generative ai", "llm", "large language model"),
    "llm": ("llm", "large language model", "genai"),
    "rag": ("rag", "retrieval", "retrieval augmented", "vector", "faiss", "qdrant", "embeddings"),
    "agents": ("agents", "agentic", "langgraph", "multi-agent", "crewai", "autogen", "mcp"),
    "agent": ("agent", "agentic", "langgraph", "multi-agent", "crewai", "autogen", "mcp"),
    "backend": ("backend", "fastapi", "python", "api", "microservices"),
    "nlp": ("nlp", "natural language processing", "transformers", "llm", "huggingface"),
}
WORDS = re.compile(r"[a-z0-9][a-z0-9+#.-]*", re.I)
FOLLOW_UP = re.compile(r"^(?:and\b|what about\b|how about\b|only\b)|\b(?:those|these results|same search)\b", re.I)
RECENCY = re.compile(r"\b(?:last|past|within)\s+(\d{1,2})\s+(days?|hours?)\b", re.I)
EXPERIENCE = re.compile(r"\b(?:up to|under|max(?:imum)?)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b|\b\d+\s*[-–]\s*(\d+)\s*(?:years?|yrs?)\b")
SCAN_COMMAND = re.compile(r"\b(?:scan|crawl|read|check|look through)\b", re.I)
SITE_IN_QUESTION = re.compile(r"(?<![\w@])(?:https?://[^\s<>\"']+|(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s<>\"']*)?)", re.I)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    previous_query: str = Field(default="", max_length=500)
    mode: Literal["search", "scan"] = "search"
    sites: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(default_factory=list, max_length=MAX_SITES)
    job_id: str = Field(default="", max_length=160)
    use_ai: bool = False


class SaveChatJobRequest(BaseModel):
    job_id: str = Field(default="", max_length=160)
    title: str = Field(min_length=1, max_length=250)
    company: str = Field(default="", max_length=150)
    url: str = Field(min_length=8, max_length=2048)
    location: str = Field(default="", max_length=300)
    work_mode: str = Field(default="unknown", max_length=40)
    description: str = Field(default="", max_length=8000)
    origin: str = Field(default="chat_save", max_length=80)
    tracker_status: Literal["new", "shortlisted", "applied", "skipped"] = "shortlisted"


def source_catalog(ledger: AarohLedger, *, demo: bool, query: str = "") -> dict:
    rows: dict[str, dict] = {}

    def add(name: str, url: str, kind: str, origin: str, location: str = "", *, scan: bool = False):
        if is_public_http_url(url):
            key = canonicalize_url(url)
            rows.setdefault(key, {"name": name, "url": url, "kind": kind, "origin": origin,
                                  "location": location, "scan": bool(scan and not manual_portal(url))})

    for company in ledger.list_companies():
        add(company["name"], company["careers_url"], "employer", "Research ledger", scan=True)
        for key in company.get("board_keys", []):
            try:
                board = parse_board(key)
            except ValueError:
                continue
            add(company["name"], BOARD_URLS[board["provider"]] + board["slug"], "ATS", "Research ledger", scan=True)
    if not demo:
        cached_static = _STATIC_SOURCES_CACHE.get("catalog")
        if cached_static is None:
            static_rows: dict[str, dict] = {}
            def _add_static(name: str, url: str, kind: str, origin: str, location: str = "", *, scan: bool = False):
                if is_public_http_url(url):
                    key = canonicalize_url(url)
                    static_rows.setdefault(key, {"name": name, "url": url, "kind": kind, "origin": origin,
                                                 "location": location, "scan": bool(scan and not manual_portal(url))})
            for seed in BENGALURU_DEFAULT_SEEDS:
                _add_static(seed["name"], seed["careers_url"], "employer", "Aaroh seeds", "Bengaluru", scan=True)
            for name, url, kind in HANDOFF_SOURCES:
                _add_static(name, url, kind, "Antigravity handoff", "Hyderabad" if name == "T-Hub" else "", scan=kind == "ecosystem")
            for name, url in PORTALS:
                _add_static(name, url, "manual portal", "Antigravity handoff")
            for row in configured_sources():
                kind = row["kind"]
                url = row["url"]
                if kind in BOARD_URLS:
                    url = BOARD_URLS[kind] + str(row["id"]).removeprefix(kind + "-")
                _add_static(row["name"] or url, url, "ATS" if kind in BOARD_URLS else kind, "Original Aaroh",
                            row.get("region") or "", scan=kind in {"careers", *BOARD_URLS})
            roster = ROOT / "data" / "MASTER_1000_PLUS_AI_TECH_ORGANIZATIONS.csv"
            if roster.is_file():
                with roster.open(encoding="utf-8-sig", newline="") as file:
                    for row in csv.DictReader(file):
                        domain = (row.get("corporate_domain") or "").strip()
                        if domain:
                            try:
                                url = public_site(domain)
                            except ValueError:
                                continue
                            _add_static(row.get("company_name") or domain, url, "employer", "Organization roster",
                                        row.get("primary_city") or "", scan=True)
            cached_static = list(static_rows.values())
            _STATIC_SOURCES_CACHE["catalog"] = cached_static
        for entry in cached_static:
            rows.setdefault(canonicalize_url(entry["url"]), entry)

    terms = query.lower().split()
    matched = [row for row in rows.values() if all(
        term in " ".join(str(value) for value in row.values()).lower() for term in terms
    )]
    return {"sources": matched[:50], "total": len(matched)}


def legacy_jobs(path: Path) -> tuple[list[dict], str]:
    if not path.is_file():
        return [], "unavailable"
    try:
        st = path.stat()
        sig = (int(st.st_mtime_ns), int(st.st_size))
        cache_key = str(path.resolve())
        cached = _LEGACY_JOBS_CACHE.get(cache_key)
        if cached and cached[0] == sig:
            return cached[1], "searched"
    except OSError:
        sig = (0, 0)
        cache_key = str(path)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs_ledger)")}
            if not {"job_id", "title", "company", "job_url"} <= columns:
                return [], "unavailable"
            defaults = {
                "location": "", "description": "", "portal": "", "availability_status": "UNKNOWN",
                "eligibility_status": "NEEDS_REVIEW", "application_status": "", "decision_status": "",
                "status": "", "posted_at": "", "remote_type": "", "eligibility_reason": "",
                "experience_range_raw": "", "availability_checked_at": "", "availability_expires_at": "",
                "selection_score": "",
            }
            # Only fixed, internal names are interpolated. Older ledgers can lack audit columns.
            optional = [key if key in columns else f"'{fallback}' AS {key}" for key, fallback in defaults.items()]
            sql = ", ".join(["job_id", "title", "company", "job_url", *optional])
            rows = conn.execute(f"SELECT {sql} FROM jobs_ledger").fetchall()
    except sqlite3.Error:
        return [], "unavailable"
    items = []
    now = datetime.now(timezone.utc)
    for row in rows:
        availability = row["availability_status"] or "UNKNOWN"
        expires = parse_date(row["availability_expires_at"])
        if availability == "OPEN" and expires and expires < now:
            availability = "STALE CHECK"
        status = row["status"] or ""
        applied = (row["application_status"] or "").startswith("APPLIED") or status.startswith("APPLIED")
        tracker = "applied" if applied else "shortlisted" if row["decision_status"] == "APPROVED" else (
            "skipped" if row["decision_status"] in {"REJECTED", "ARCHIVED"} or status.startswith("SKIPPED") else "new"
        )
        items.append({**dict(row), "source_url": row["job_url"], "work_mode": row["remote_type"],
                      "listing_verification": availability.lower().replace(" ", "_"), "tracker_status": tracker,
                      "match_eligibility": row["eligibility_status"], "origin": "Original Aaroh",
                      "last_checked_at": row["availability_checked_at"], "experience_raw": row["experience_range_raw"]})
    _LEGACY_JOBS_CACHE[cache_key] = (sig, items)
    return items, "searched"


def parse_date(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def plain(value, limit: int = 300) -> str:
    return redact_secrets(" ".join(str(value or "").split()))[:limit]


def matching_terms(query: str) -> list[str]:
    location_words = {part for aliases in LOCATIONS.values() for alias in aliases for part in alias.split()}
    return list(dict.fromkeys(
        token for found in WORDS.findall(query.lower())
        if (token := found.strip(".-")) and token not in STOP and token not in location_words
        and len(token) > 1 and not token.isdigit() and token not in {"days", "hours", "day", "hour", "today", "yesterday"}
    ))[:10]


def relevance(terms: list[str], title: str, detail: str) -> int:
    title_words = set(WORDS.findall(title.lower()))
    detail_words = set(WORDS.findall(detail.lower()))
    title_l, detail_l = title.lower(), detail.lower()

    def contains(term: str, words: set[str], text: str) -> bool:
        return any(variant in words if " " not in variant else variant in text
                   for variant in ROLE_ALIASES.get(term, (term,)))

    return sum(5 if contains(term, title_words, title_l) else 1 if contains(term, detail_words, detail_l) else 0
               for term in terms)


def excerpt_for(description: str, query: str) -> str:
    terms = matching_terms(query)
    snippets = [plain(line) for line in re.split(r"\n+|(?<=[.!?])\s+", description) if len(line.strip()) >= 18]
    return max(snippets, key=lambda line: relevance(terms, "", line), default=plain(description))


def job_card(
    row: dict,
    query: str,
    *,
    jd_sim: float | None = None,
    exp_evidence: str | None = None,
    highlights: list[str] | None = None,
) -> dict:
    breakdown = row.get("breakdown") or {}
    url = row.get("source_url") or row.get("official_apply_url") or ""
    official = row.get("official_apply_url") or ""
    apply_verified = row.get("apply_url_verification") == "verified_official"
    similarity = jd_sim if jd_sim is not None else breakdown.get("similarity_score")
    return {
        "job_id": row["job_id"], "title": plain(row["title"], 180), "company": plain(row["company"], 100),
        "location": plain(row.get("location"), 120), "work_mode": row.get("work_mode") or "",
        "origin": row["origin"], "listing": row.get("listing_verification") or "unknown",
        "apply_status": row.get("apply_url_verification") or "unverified",
        "fit": row.get("match_eligibility") or breakdown.get("eligibility"),
        "score": row.get("match_score"), "legacy_score": row.get("selection_score"),
        "similarity": round(float(similarity), 1) if isinstance(similarity, (int, float)) else None,
        "tracker": row.get("tracker_status", "new"),
        "posted_at": row.get("posted_at"), "checked_at": row.get("last_checked_at"),
        "experience": plain(exp_evidence or breakdown.get("jd_experience_evidence") or row.get("experience_raw")),
        "excerpt": excerpt_for(str(row.get("description") or ""), query),
        "jd_highlights": (highlights or breakdown.get("jd_highlights") or [])[:4],
        "matched_skills": breakdown.get("matched_skills", [])[:8],
        "matching_projects": breakdown.get("matching_projects", [])[:3],
        "unknowns": breakdown.get("unknowns", [])[:6], "fit_reason": plain(row.get("eligibility_reason")),
        "url": url if is_public_http_url(url) else "",
        "apply_url": official if apply_verified and is_public_http_url(official) else "",
        "detail": row["origin"] == "Aaroh research",
        "saveable": row["origin"] != "Aaroh research" and is_public_http_url(url),
    }


def rank_jobs(rows: list[dict], query: str, *, profile: ProfileInput | None = None) -> list[dict]:
    query = query.lower().replace("on-site", "onsite")
    terms = matching_terms(re.sub(r"\b(?:get|with)\b", "", query))
    focus_terms = [term for term in terms if term not in {"engineer", "engineering", "developer", "scientist",
                                                         "analyst", "specialist", "associate", "software"}]
    location_terms = [(key, aliases) for key, aliases in LOCATIONS.items()
                      if any(re.search(r"\b" + alias + r"\b", query) for alias in aliases)]
    cities = [aliases for key, aliases in location_terms if key not in {"remote", "hybrid", "onsite", "india"}]
    modes = [key for key, _ in location_terms if key in {"remote", "hybrid", "onsite"}]
    recency = RECENCY.search(query)
    now = datetime.now(timezone.utc)
    cutoff = None
    if recency:
        span = int(recency[1])
        cutoff = now - (timedelta(hours=span) if recency[2].startswith("hour") else timedelta(days=span))
    elif re.search(r"\b(?:latest|recent|this week|past week|last week|today|yesterday)\b", query):
        cutoff = now - timedelta(days=1 if "today" in query else 2 if "yesterday" in query else 7)
    experience = EXPERIENCE.search(query)
    cap = float(experience[1] or experience[2]) if experience else None
    explicit_senior = bool(re.search(r"\b(?:senior|staff|principal|lead|architect|manager|director|experienced|all experience)\b", query))
    required_status = next((status for status in ("shortlisted", "applied", "skipped")
                            if re.search(r"\b" + status + r"\b", query)), None)
    verified_only = bool(re.search(r"\b(?:verified|confirmed open)\b", query))
    want_fit = bool(re.search(r"\b(?:fit|best|top|matches?|recommend)\b", query))
    want_open = bool(re.search(r"\b(?:open|active)\b", query))

    candidates: list[tuple[tuple[Any, ...], dict, str, str | None]] = []
    for row in rows:
        listing = row.get("listing_verification") or ""
        is_open = listing in {"verified_open", "open"}
        if required_status and row.get("tracker_status") != required_status:
            continue
        if (verified_only and listing != "verified_open") or (want_open and not is_open):
            continue
        if not required_status and (listing == "closed" or row.get("tracker_status") in {"applied", "skipped"}):
            continue
        elig_l = str(row.get("match_eligibility") or "").lower()
        if not required_status and profile is not None and not explicit_senior and elig_l == "ineligible":
            continue
        location = str(row.get("location") or "").lower()
        mode = str(row.get("work_mode") or "").lower()
        if modes and not any(item in mode or item in location for item in modes):
            continue
        if cities and not any(city in location for aliases in cities for city in aliases):
            continue
        if "india" in dict(location_terms) and not cities and not (
            any(place in location for key, aliases in LOCATIONS.items() if key not in {"remote", "hybrid", "onsite"} for place in aliases)
            or row.get("remote_scope") in {"india", "worldwide"}
        ):
            continue
        posted = parse_date(row.get("posted_at"))
        if cutoff and (not posted or posted < cutoff or posted > now):
            continue
        row_title = str(row.get("title") or "")
        detail = str(row.get("description") or "")[:9000]
        exp_min = row.get("experience_min_years")
        exp_quote = row.get("experience_raw")
        if exp_min is None:
            exp_min, _, extracted_quote = extract_experience_bounds(f"{row_title}\n{row.get('experience_raw') or ''}\n{detail[:5000]}")
            exp_quote = extracted_quote or exp_quote
        if cap is not None:
            if exp_min is None or exp_min > cap:
                continue
        elif profile is not None and not required_status and not explicit_senior:
            bd_ff = (row.get("breakdown") or {}).get("fresher_fit")
            senior_title = bool(SENIOR_TITLE_RE.search(row_title) and not ENTRY_TITLE_RE.search(row_title))
            if bd_ff == "experienced_only" or senior_title or (exp_min is not None and exp_min > float(profile.max_experience_years)):
                continue

        title_text = f"{row['title']} {row['company']}"
        if focus_terms and not relevance(focus_terms, title_text, detail):
            continue
        found = relevance(terms, title_text, detail)
        if terms and not found:
            continue
        fit = row.get("match_score") or 0
        legacy_fit = row.get("selection_score")
        if not isinstance(legacy_fit, (int, float)):
            legacy_fit = 0
        candidates.append(((found, 1 if is_open else 0, fit, legacy_fit), row, detail, exp_quote))

    # Bound deep cosine vectorization to top candidates for snappy sub-100ms chat UX.
    candidates.sort(key=lambda item: item[0], reverse=True)
    src_vec = prepare_profile_similarity(profile, query=query) if profile is not None else None
    q_vec = prepare_similarity_source(" ".join(terms)) if terms else None

    ranked: list[tuple[tuple[Any, ...], dict, float, str | None, list[str]]] = []
    for base_key, row, detail, exp_quote in candidates[:220]:
        found, is_open, fit, legacy_fit = base_key
        bd = row.get("breakdown") or {}
        existing_sim = bd.get("similarity_score")
        if isinstance(existing_sim, (int, float)) and not terms:
            jd_sim = float(existing_sim)
        elif src_vec is not None and profile is not None:
            jd_sim = compute_jd_similarity(profile, row["title"], detail[:5500], query=query, precomputed_src=src_vec)
        else:
            jd_sim = float(existing_sim or 0.0)
        q_sim = compute_text_similarity(" ".join(terms), row["title"], f"{row['company']} {detail[:4500]}", precomputed_src=q_vec) if q_vec is not None else 0.0
        posted = parse_date(row.get("posted_at"))
        native = row["origin"] in {"Aaroh research", "Live site scan"}
        highlights = bd.get("jd_highlights") or (
            extract_jd_highlights(row["title"], detail, profile.skills, limit=4) if profile is not None else []
        )
        score_key = (
            found,
            round(q_sim, 1),
            round(jd_sim, 1),
            fit if want_fit else 0,
            is_open,
            native,
            legacy_fit if want_fit else 0,
            posted or datetime.min.replace(tzinfo=timezone.utc),
            fit,
        )
        ranked.append((score_key, row, jd_sim, exp_quote, highlights))

    ranked.sort(key=lambda entry: entry[0], reverse=True)
    seen = set()
    cards = []
    for _, row, jd_sim, exp_quote, highlights in ranked:
        url = row.get("official_apply_url") or row.get("posting_url") or row.get("source_url")
        key = canonicalize_url(url) if is_public_http_url(url) else row["job_id"]
        if key in seen:
            continue
        seen.add(key)
        cards.append(job_card(row, query, jd_sim=jd_sim, exp_evidence=exp_quote, highlights=highlights))
        if len(cards) >= 8:
            break
    return cards


def create_chat_router(ledger: AarohLedger, *, demo: bool, legacy_path: Path) -> APIRouter:
    router = APIRouter(prefix="/api/research-chat", tags=["Research chat"])
    scan_slots = asyncio.Semaphore(3)

    @router.get("/sources")
    def sources(q: str = Query("", max_length=150)):
        return source_catalog(ledger, demo=demo, query=q)

    @router.post("")
    async def chat(request: ChatRequest):
        query = request.message.strip()
        if not query:
            raise HTTPException(422, "Enter a research question.")
        if not request.sites and not request.job_id and SCAN_COMMAND.search(query):
            mentioned = [value.rstrip(".,;!?)") for value in SITE_IN_QUESTION.findall(query)]
            if len(mentioned) > MAX_SITES:
                raise HTTPException(422, f"Scan up to {MAX_SITES} sites at a time.")
            if mentioned:
                question = SCAN_COMMAND.sub("", SITE_IN_QUESTION.sub("", query)).strip(" ,;.!?")
                return await scan(question or "Show jobs", mentioned)
        if request.previous_query and FOLLOW_UP.search(query):
            # Location refinements replace the old location so city filters do not accumulate.
            previous = request.previous_query
            for key, names in LOCATIONS.items():
                if key not in {"remote", "hybrid", "onsite", "india"} and any(
                    re.search(r"\b" + name + r"\b", query, re.I) for name in names
                ):
                    for city, aliases in LOCATIONS.items():
                        if city not in {"remote", "hybrid", "onsite", "india"}:
                            previous = re.sub(r"\b(?:" + "|".join(aliases) + r")\b", "", previous, flags=re.I)
                    break
            query = (query + " " + previous)[:500]

        if request.mode == "scan":
            return await scan(query, request.sites)

        current = [{**row, "origin": "Aaroh research"} for row in await asyncio.to_thread(ledger.list_jobs_with_details)
                   if row.get("active") or row.get("tracker_status") != "new"]
        old, legacy_state = ([], "disabled in demo") if demo else await asyncio.to_thread(legacy_jobs, legacy_path)
        saved = await asyncio.to_thread(ledger.get_profile)
        profile = ProfileInput.model_validate(saved["profile"]) if saved else None
        if request.job_id:
            row = next((item for item in [*current, *old] if item["job_id"] == request.job_id), None)
            if not row:
                raise HTTPException(404, "This job is no longer in the searchable ledgers.")
            desc = str(row.get("description") or "")
            jd_sim = compute_jd_similarity(profile, row["title"], desc[:5500], query=query) if profile else None
            highlights = extract_jd_highlights(row["title"], desc, profile.skills, limit=4) if profile else []
            _, _, exp_quote = extract_experience_bounds(f"{row.get('title') or ''}\n{row.get('experience_raw') or ''}\n{desc[:5000]}")
            card = job_card(row, query, jd_sim=jd_sim, exp_evidence=exp_quote, highlights=highlights)
            answer = f"Here is the recorded evidence for {card['title']} at {card['company']}."
            if card["matched_skills"]:
                answer += f" Your saved profile matches {', '.join(card['matched_skills'][:4])}."
            if card["unknowns"] or card["fit_reason"]:
                answer += " Review the fit evidence below before relying on this match."
            return {"answer": answer,
                    "jobs": [card], "query": request.previous_query or query, "legacy": legacy_state}
        cards = rank_jobs([*current, *old], query, profile=profile)
        scopes = "the Aaroh research ledger" if legacy_state != "searched" else "both Aaroh ledgers"
        answer = f"I found {len(cards)} result{'s' if len(cards) != 1 else ''} in {scopes}." if cards else (
            f"I found no matching jobs in {scopes}. Try a role or company name, change the location, or scan selected sources."
        )
        route_used = "local_deterministic"
        if request.use_ai and cards and not demo:
            from aaroh.llm_router import ExplanationOutput, PolicyViolationError, TaskModelRouter, local_explanation_template

            top_card = cards[0]
            router_client = TaskModelRouter(ledger)
            try:
                ai_res = await router_client.route_task(
                    task="candidate_explanation_with_explicit_opt_in",
                    data_class="public_job_evidence",
                    payload={
                        "query": query,
                        "top_matches": [
                            {"title": c["title"], "company": c["company"], "location": c["location"], "fit": c["fit"], "score": c["score"], "origin": c["origin"]}
                            for c in cards[:5]
                        ],
                    },
                    schema_cls=ExplanationOutput,
                    fallback_fn=lambda: local_explanation_template(
                        top_card["title"], top_card["company"], top_card.get("matched_skills", []), top_card.get("unknowns", [])
                    ),
                    cloud_resume_explanation_opt_in=False,
                )
                route_used = ai_res.get("route_alias", "local_deterministic")
                if route_used != "local_evidence_templates":
                    answer = f"{answer} AI brief ({route_used}): {ai_res['output'].summary}"
            except PolicyViolationError:
                route_used = "local_policy_blocked"
        return {"answer": answer, "jobs": cards, "query": query, "legacy": legacy_state, "route": route_used}

    @router.post("/save")
    def save_chat_job(req: SaveChatJobRequest) -> dict:
        if not is_public_http_url(req.url):
            raise HTTPException(400, "Enter a valid public HTTP(S) URL for the listing.")
        canon = canonicalize_url(req.url)
        dom = extract_registrable_domain(canon)
        jid = req.job_id.strip() or f"chat:{stable_hash(canon, 18)}"
        cid = f"co-{stable_hash((req.company or dom).lower(), 10)}"
        wm = normalize_work_mode(req.work_mode, req.location)
        posting = NormalizedPosting(
            job_id=jid,
            source_id=f"chat:{dom or 'source'}",
            company_id=cid,
            company=(req.company or dom or "Employer").strip(),
            company_domain=dom,
            title=req.title.strip(),
            location=req.location.strip(),
            work_mode=wm,  # type: ignore[arg-type]
            description=req.description.strip(),
            official_apply_url=req.url.strip(),
            source_url=canon,
            listing_verification=ListingVerificationStatus.UNVERIFIED_LEAD,
            apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
            snapshot_completeness="lead_only",
            imported=True,
        )
        ledger.upsert_jobs_direct([posting])
        prof = ledger.get_profile()
        detail_row = ledger.get_job_detail(jid)
        if prof and detail_row:
            p_obj = ProfileInput(**prof["profile"])
            stored_posting = NormalizedPosting(
                job_id=detail_row["job_id"],
                source_id=detail_row["source_id"],
                company_id=detail_row["company_id"],
                company=detail_row["company"],
                company_domain=detail_row["company_domain"],
                title=detail_row["title"],
                location=detail_row["location"],
                work_mode=detail_row["work_mode"],
                remote_scope=detail_row["remote_scope"],
                description=detail_row["description"],
                official_apply_url=detail_row["official_apply_url"],
                source_url=detail_row["source_url"],
                posted_at=detail_row["posted_at"],
                posted_at_precision=detail_row["posted_at_precision"],
                listing_verification=detail_row["listing_verification"],
                apply_url_verification=detail_row["apply_url_verification"],
                snapshot_completeness=detail_row["snapshot_completeness"],
                imported=detail_row["imported"],
                quotes=detail_row.get("quotes") or [],
            )
            bd = evaluate_posting(stored_posting, p_obj)
            ledger.save_match(
                job_id=jid,
                content_hash=detail_row.get("content_hash") or stable_hash(canon, 20),
                profile_version=prof["profile_version"],
                policy_version=POLICY_VERSION,
                matcher_version=MATCHER_VERSION,
                breakdown=bd,
            )
        ledger.set_tracker_status(jid, TrackerStatus(req.tracker_status), note=f"Promoted from {req.origin}", recorded_by="ResearchChat")
        return {"saved": True, "job": ledger.get_job_detail(jid)}

    async def scan(query: str, inputs: list[str]) -> dict:
        if not inputs:
            raise HTTPException(422, "Add at least one site before scanning.")
        try:
            sites = list(dict.fromkeys(public_site(value) for value in inputs))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        async def read_site(url):
            async with scan_slots:
                return await crawl_site(url, fixture=demo)

        results = await asyncio.gather(*(read_site(url) for url in sites))
        saved = await asyncio.to_thread(ledger.get_profile)
        profile = ProfileInput.model_validate(saved["profile"]) if saved else None
        rows, reports = [], []
        for result in results:
            for post in result["postings"]:
                row = {**post, "origin": "Live site scan" if not demo else "Demo site scan"}
                if profile:
                    breakdown = evaluate_posting(NormalizedPosting.model_validate(post), profile).model_dump(mode="json")
                    row.update(breakdown=breakdown, match_score=breakdown["score"], match_eligibility=breakdown["eligibility"])
                rows.append(row)
            pages = [
                {"url": page["url"], "title": page["title"], "checked_at": page["checked_at"],
                 "snippet": excerpt_for(page["text"], query)}
                for page in result["pages"]
            ]
            reports.append({"url": result["url"], "pages": pages, "boards": result["boards"][:2],
                            "issues": list(dict.fromkeys(result["issues"])), "postings": len(result["postings"])})
        cards = rank_jobs(rows, query, profile=profile)
        total = sum(len(report["pages"]) for report in reports)
        answer = f"I read {total} web page{'s' if total != 1 else ''} across {len(sites)} selected source{'s' if len(sites) != 1 else ''}."
        if cards:
            answer += f" Here are {len(cards)} matching listings."
        elif rows:
            answer += " The listings returned by these sources did not match the question."
        else:
            answer += " The scan returned no structured listings. The source report shows which pages responded."
        return {"answer": answer, "jobs": cards, "reports": reports, "query": query}

    return router
