import asyncio
import os
import sys
import re
import json
import uuid
import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from db.database import upsert_job, get_pipeline_stats, SessionLocal, JobPosting
from modules.ingest import RawLead, SourceRunReport, ingest_leads, normalize_text, clean_url, extract_canonical_requisition_id
from modules.selection_scorer import score_job
from modules.url_validator import check_url_health, IRRELEVANT_TITLES
from modules.job_policy import eligibility, is_valid_job_url, posting_time

CANDIDATE_PATH = os.path.join(BASE_DIR, "config", "candidate_profile.json")


def load_candidate_profile() -> Dict[str, Any]:
    if os.path.exists(CANDIDATE_PATH):
        try:
            with open(CANDIDATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[JobScout] Error reading candidate_profile.json: {e}")
    return {
        "career_preferences": {
            "target_roles": [
                "Generative AI Engineer",
                "Agentic AI Developer",
                "LLM Application Engineer",
                "LangGraph / AI Agent Engineer",
                "Junior AI Engineer"
            ],
            "preferred_locations": ["Hyderabad", "Bengaluru", "Remote", "India"]
        }
    }


def clean_job_id(title: str, company: str, url: str) -> str:
    _, jid = extract_canonical_requisition_id(
        portal="generic",
        clean_u=clean_url(url),
        company=company or "",
        title=title or ""
    )
    return jid


def resolve_official_apply_url(company: str, raw_url: str) -> str:
    return clean_url(raw_url or "")


async def scrape_via_jobspy(
    search_term: str = "Junior AI Engineer",
    location: str = "Hyderabad, India",
    results_wanted: int = 15,
    hours_old: int = 72,
    sites: Optional[List[str]] = None,
    is_remote: bool = False,
    country_indeed: str = "india"
) -> Tuple[List[RawLead], SourceRunReport]:
    """
    Runs multi-board scraping via python-jobspy with full description fetching.
    Returns typed RawLeads and a SourceRunReport without swallowing errors.
    """
    leads: List[RawLead] = []
    run_id = f"jobspy_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    started_at = time.monotonic()
    report = SourceRunReport(
        run_id=run_id,
        source="jobspy:"+','.join(sites or ['linkedin', 'indeed']),
        machine="pc" if sys.platform.startswith("win") else "vm",
        query={
            "search_term": search_term,
            "location": location,
            "results_wanted": results_wanted,
            "hours_old": hours_old,
            "sites": sites or ["linkedin", "indeed"]
        }
    )

    try:
        from jobspy import scrape_jobs
        target_sites = sites if sites else ["linkedin", "indeed"]
        loop = asyncio.get_event_loop()
        df = await loop.run_in_executor(
            None,
            lambda: scrape_jobs(
                site_name=target_sites,
                search_term=search_term,
                google_search_term=search_term+' jobs near '+location,
                location=location,
                results_wanted=results_wanted,
                hours_old=hours_old,
                country_indeed=country_indeed,
                is_remote=is_remote,
                linkedin_fetch_description=True,
                fetch_description=True,
                verbose=0
            )
        )

        if df is None or df.empty:
            # JobSpy can swallow transport errors and return an empty frame.
            # Do not promote that into a successful source check.
            report.error_text = 'No rows returned; adapter did not expose a confirmed successful source response.'
            report.http_errors_count = 1
        if df is not None and not df.empty:
            report.rows_returned = len(df)
            from modules.employer_discovery import register_employers, employer_evidence
            register_employers(df.to_dict('records'))
            for _, row in df.iterrows():
                t = normalize_text(row.get("title"))
                c = normalize_text(row.get("company"))
                loc = normalize_text(row.get("location")) or location
                raw_u = normalize_text(row.get("job_url"))
                site_name = normalize_text(row.get("site")) or "jobspy"
                desc = normalize_text(row.get("description"))
                raw_date = row.get("date_posted")

                if not raw_u or not is_valid_job_url(raw_u):
                    continue
                if not t:
                    continue

                posted_dt = None
                precision = "unknown"
                if raw_date is not None:
                    try:
                        posted_dt = posting_time(raw_date)
                        precision = "date" if isinstance(raw_date, str) and len(raw_date) == 10 else "datetime"
                    except Exception:
                        pass

                exp_raw = normalize_text(getattr(row, "experience_range", None))
                evidence = {"employer": employer_evidence(row)}
                direct = normalize_text(row.get("job_url_direct"))
                if direct and direct != raw_u and is_valid_job_url(direct):
                    evidence["employer_posting_url"] = direct

                leads.append(RawLead(
                    source=f"jobspy:{site_name.lower()}",
                    source_url=raw_u,
                    title=t,
                    company=c or "Unknown Company",
                    location=loc,
                    description=desc,
                    posted_at=posted_dt,
                    posted_at_precision=precision,
                    description_source="jobspy",
                    lead_only=bool(not desc or len(desc) < 200),
                    experience_range_raw=exp_raw,
                    evidence=evidence
                ))
    except Exception as e:
        report.error_text = str(e)
        report.http_errors_count = 1
        print(f"[JobSpy Warning] Scrape note for '{search_term}': {e}")

    report.duration_seconds = round(time.monotonic() - started_at, 2)
    return leads, report


async def scrape_via_duckduckgo_dorks(
    query_roles: Optional[List[str]] = None,
    locations: Optional[List[str]] = None,
    max_results: int = 8
) -> Tuple[List[RawLead], SourceRunReport]:
    """
    Searches DuckDuckGo for live hiring requisitions without fabricating dates,
    companies, or locations. Snippet-only results are tagged as lead_only.
    """
    leads: List[RawLead] = []
    run_id = f"ddg_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    started_at = time.monotonic()
    report = SourceRunReport(
        run_id=run_id,
        source="duckduckgo_dorks",
        machine="pc" if sys.platform.startswith("win") else "vm",
        query={"max_results": max_results}
    )

    ddgs_instance = None
    try:
        try:
            from duckduckgo_search import DDGS
            ddgs_instance = DDGS()
        except ImportError:
            from ddgs import DDGS
            ddgs_instance = DDGS()
    except Exception as e_import:
        report.error_text = f"DDGS import error: {e_import}"
        report.http_errors_count = 1
        return leads, report

    dork_queries = [
        ('site:linkedin.com/jobs/view ("AI Fresher" OR "Junior AI Engineer" OR "Python AI" OR "AI Trainee") ("Hyderabad" OR "Bengaluru" OR "Pune" OR "Noida" OR "India")', "LinkedIn"),
        ('site:linkedin.com/jobs/view ("AI Fresher" OR "Python Developer" OR "Machine Learning Intern") ("Ahmedabad" OR "Jaipur" OR "Indore" OR "Kochi" OR "Chennai")', "LinkedIn"),
        ('site:in.indeed.com/viewjob ("AI Fresher" OR "Junior AI Engineer" OR "Python AI" OR "AI Trainee") ("India" OR "Remote" OR "Hyderabad" OR "Pune")', "Indeed"),
        ('site:in.indeed.com/viewjob ("Machine Learning Fresher" OR "Data Science Intern" OR "Python AI") ("Noida" OR "Ahmedabad" OR "Gurgaon" OR "Remote")', "Indeed"),
        ('site:naukri.com/job-listings ("AI Fresher" OR "Junior AI Engineer" OR "Generative AI" OR "Python AI") ("Fresher" OR "0-1 Years")', "Naukri"),
        ('site:linkedin.com/jobs/view ("AI Engineer" OR "Python" OR "Generative AI" OR "Machine Learning") ("Aabasoft" OR "Quytech" OR "Bacancy" OR "Techugo" OR "Appinventiv" OR "Dotsquares" OR "Mindinventory" OR "Coducer" OR "TensorGo")', "LinkedIn"),
        ('site:linkedin.com/jobs/view ("Junior AI Engineer" OR "Python AI Developer" OR "Generative AI") ("Dubai" OR "United Arab Emirates" OR "Singapore" OR "Worldwide Remote")', "LinkedIn"),
        ('site:jobs.lever.co ("AI Engineer" OR "Generative AI" OR "Machine Learning" OR "Python") "India"', "Lever"),
        ('site:boards.greenhouse.io ("AI Engineer" OR "Generative AI" OR "Machine Learning" OR "Python") "India"', "Greenhouse")
    ]

    total_results_count = 0
    for q, default_portal in dork_queries:
        try:
            results = list(ddgs_instance.text(q, max_results=max_results))
        except Exception as e_query:
            report.http_errors_count += 1
            continue

        from modules.vacancy_contract import specific_posting_url
        from modules.vacancy_identity import unswap_title_company
        _role_hint_re = re.compile(
            r"\b(engineer|developer|scientist|researcher|intern|internship|fellow|analyst|architect|specialist|associate|mlops|ai|ml|llm|nlp|genai|python|backend|software|data|applied|founding)\b",
            re.I,
        )
        _portal_name_re = re.compile(
            r"^(lever|greenhouse|ashby|linkedin|indeed|naukri(?:\.com)?|glassdoor|wellfound|built\s*in|ottoroles|workday|company on portal)$",
            re.I,
        )
        _seo_junk_re = re.compile(
            r"\b\d+\s+(?:days?|hours?|weeks?|months?)\s+ago\b|\bopenings?\s+in\b|\bopen\s+positions\b|\b\d+\+?\s+(?:jobs?|openings?|vacancies)\b|^browse\b|\bjobs?\s+in\s+[a-z]+\b.*\b\d{4}\b",
            re.I,
        )
        total_results_count += len(results)
        for r in results:
            title_raw = normalize_text(r.get("title")) or ""
            snippet = normalize_text(r.get("body")) or ""
            link = normalize_text(r.get("href")) or ""

            if not link or not is_valid_job_url(link):
                continue
            if not link.lower().startswith("file://") and not specific_posting_url(link):
                continue
            if not title_raw or _seo_junk_re.search(title_raw):
                continue

            cleaned_raw = re.sub(
                r"\s*[-|]\s*(?:Lever|Greenhouse|Ashby|LinkedIn|Indeed|Naukri(?:\.com)?|Glassdoor|Wellfound|Built\s*In|Ottoroles)\b.*$",
                "",
                title_raw,
                flags=re.I,
            ).strip()

            company = None
            title = cleaned_raw or title_raw
            parts = [p.strip() for p in re.split(r"\s+(?:-|\|)\s+", cleaned_raw) if p.strip()]
            if len(parts) >= 2:
                left = parts[0]
                right = parts[1].split(" hiring ")[0].strip()
                if not _portal_name_re.match(right) and len(right) <= 80:
                    title, company = unswap_title_company(left, right)
                else:
                    title = left

            if not title or _portal_name_re.match(title) or _seo_junk_re.search(title):
                continue
            if not _role_hint_re.search(title):
                continue

            # Determine portal
            link_lower = link.lower()
            if "lever.co" in link_lower:
                portal = "Lever"
            elif "greenhouse.io" in link_lower:
                portal = "Greenhouse"
            elif "ashbyhq.com" in link_lower:
                portal = "Ashby"
            elif "linkedin.com" in link_lower:
                portal = "LinkedIn"
            elif "indeed.com" in link_lower:
                portal = "Indeed"
            elif "naukri.com" in link_lower:
                portal = "Naukri"
            else:
                portal = default_portal

            leads.append(RawLead(
                source=f"dork:{portal.lower()}",
                source_url=link,
                title=title[:120],
                company=company or "Company on Portal",
                location=None,  # Do not fabricate location
                description=None,  # Snippet is NOT a full description
                posted_at=None,    # Do not fabricate "Within last 24 hours"
                posted_at_precision="unknown",
                raw_snippet=snippet,
                lead_only=True,
                description_source="snippet"
            ))
        await asyncio.sleep(0.2)

    report.rows_returned = total_results_count
    report.duration_seconds = round(time.monotonic() - started_at, 2)
    return leads, report


_scout_cycle_lock = asyncio.Lock()


async def verify_and_ingest(leads, report=None):
    from modules.url_validator import batch_validate_jobs
    initial = await asyncio.to_thread(ingest_leads, leads, report)
    if not leads:
        return initial
    records = [{'job_url':lead.source_url,'title':lead.title,'company':lead.company,
                'description':lead.description,'description_source':lead.description_source,'evidence':lead.evidence or {}} for lead in leads]
    checked = await batch_validate_jobs(records,concurrency=3)
    for lead, row in zip(leads,checked):
        lead.description = row.get('description')
        lead.description_source = row.get('description_source',lead.description_source)
        lead.evidence = row.get('evidence',{})
    await asyncio.to_thread(ingest_leads, leads)
    return initial


async def run_live_scout_and_score(search_roles=None, locations=None, force=False):
    if _scout_cycle_lock.locked():
        return {'status': 'already_running', 'total_scraped': 0, 'high_odds_matches': 0}
    async with _scout_cycle_lock:
        from modules.discovery_lock import discovery_lock
        with discovery_lock() as acquired:
            if not acquired:
                return {'status':'already_running','total_scraped':0,'high_odds_matches':0}
            return await _run_live_scout_and_score(search_roles, locations, force=force)


async def _run_live_scout_and_score(
    search_roles: Optional[List[str]] = None,
    locations: Optional[List[str]] = None,
    force: bool = False
) -> Dict[str, Any]:
    from modules.evidence_discovery import run_discovery_cycle
    from modules.discovery_settings import load_discovery_settings
    from modules.opportunity_policy import assess_opportunity
    from modules.candidate import load_candidate_profile as candidate_profile
    from modules.board_discovery import poll_boards
    settings = load_discovery_settings()
    if not settings.enabled:
        return {'status': 'paused', 'high_odds_matches': 0, 'total_scraped': 0}
    profile = candidate_profile()
    official, boards = await asyncio.gather(run_discovery_cycle(force=force), poll_boards(profile, search_roles, locations, force=force))
    result = {**official, **{k:v for k,v in boards.items() if k.startswith('board_queries_')}}
    for key in ('total_scraped', 'sources_checked', 'source_errors'):
        result[key] = official.get(key, 0) + boards.get(key, 0)
    if result.get('source_errors'):
        result['status'] = 'partial'
    if result.get('total_scraped', 0) == 0:
        return {**result, 'high_odds_matches': 0}
    import threading
    stop_scoring = threading.Event()
    scoring = asyncio.create_task(asyncio.to_thread(_score_ledger, profile, stop_scoring))
    try:
        high_odds = await asyncio.shield(scoring)
    except asyncio.CancelledError:
        stop_scoring.set()
        await scoring
        raise
    return {**result, 'high_odds_matches':high_odds}


def _score_ledger(profile, stop_scoring):
    from modules.opportunity_policy import assess_opportunity
    high_odds = 0
    with SessionLocal() as db:
        from db.database import STICKY_STATUSES, json_object
        from modules.candidate import profile_hash
        from modules.opportunity_policy import POLICY_VERSION
        from modules.selection_scorer import deterministic_score
        from modules.vacancy_contract import USER_DECISION_STATUSES, policy_digest, posting_fingerprint, readiness
        protected_statuses = set(STICKY_STATUSES) | set(USER_DECISION_STATUSES)
        p_hash = profile_hash(profile)[:16]
        pol_hash = policy_digest()
        for job in db.query(JobPosting).yield_per(64):
            if stop_scoring.is_set():
                break
            raw = job.to_dict()
            ev = json_object(raw.get('evidence'))
            stored = json_object(ev.get('assessment'))
            c_hash = posting_fingerprint({**raw, 'evidence': ev})
            if (
                stored.get('profile_hash') == p_hash
                and stored.get('content_hash') == c_hash
                and stored.get('policy_hash') == pol_hash
                and stored.get('matcher_version') == POLICY_VERSION
            ):
                if job.eligibility_status == 'ELIGIBLE':
                    high_odds += 1
                continue
            assessment = assess_opportunity(raw, profile)
            assessment['profile_hash'] = p_hash
            assessment['content_hash'] = c_hash
            assessment['policy_hash'] = pol_hash
            assessment['matcher_version'] = POLICY_VERSION
            ev['assessment'] = assessment
            job.evidence = json.dumps(ev)
            job.profile_hash = p_hash
            job.content_hash = c_hash
            job.eligibility_status = assessment['status']
            job.eligibility_reason = assessment['summary']
            job.matched_skills = json.dumps(assessment['matched_skills'])
            job.missing_skills = json.dumps(assessment['required_skill_gaps'])
            if job.status not in protected_statuses and job.decision_status not in USER_DECISION_STATUSES:
                job.status = 'READY_TO_APPLY' if readiness({**raw, 'evidence': ev}, assessment)['shortlist_ready'] else 'NEEDS_REVIEW' if assessment['status'] != 'INELIGIBLE' else 'SKIPPED_LOW_ODDS'
            if assessment['status'] == 'ELIGIBLE':
                score = deterministic_score(raw, profile)
                job.selection_score = score.fit_score
                job.freshness_score = score.freshness_score
                job.experience_fit_score = score.experience_fit_score
                job.stack_overlap_score = score.stack_overlap_score
                job.friction_score = score.friction_score
                job.score_explanation = json.dumps(score.model_dump() if hasattr(score, 'model_dump') else {'fit_score': score.fit_score})
                high_odds += 1
            else:
                job.selection_score = 0
                job.score_explanation = json.dumps({})
        db.commit()
    return high_odds


def sync_jobs_from_remote_payload(payload_jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Ingests remote jobs securely through the shared RawLead pipeline.
    """
    leads: List[RawLead] = []
    for raw in payload_jobs:
        leads.append(RawLead(
            source=raw.get("portal", "remote_sync"),
            source_url=raw.get("job_url", ""),
            title=raw.get("title", ""),
            company=raw.get("company", ""),
            location=raw.get("location"),
            description=raw.get("description"),
            lead_only=bool(len(str(raw.get("description", ""))) < 200),
            description_source="remote_sync"
        ))
    res = ingest_leads(leads)
    return {"status": "success", "synced_jobs_count": res.total_leads_processed, "pipeline_stats": get_pipeline_stats()}


async def search_linkedin_jobs_pipeline(
    search_role: str = "Junior Generative AI Engineer",
    location: str = "Bengaluru, India",
    results_wanted: int = 10,
    hours_old: int = 72
) -> Dict[str, Any]:
    leads, report = await scrape_via_jobspy(
        search_term=search_role,
        location=location,
        results_wanted=results_wanted,
        hours_old=hours_old,
        sites=["linkedin"]
    )
    res = await verify_and_ingest(leads, report)
    return {"status": "success", "total_discovered": res.total_leads_processed, "needs_details": res.needs_details}


async def search_all_portals_pipeline(
    search_role: str = "Junior Generative AI Engineer",
    location: str = "Hyderabad, India",
    portals: Optional[List[str]] = None,
    results_wanted: int = 15,
    hours_old: int = 72
) -> Dict[str, Any]:
    return await run_live_scout_and_score(
        search_roles=[search_role],
        locations=[location]
    )
