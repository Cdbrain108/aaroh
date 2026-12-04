import os
import sys
import json
import asyncio
from typing import Dict, Any, Optional, List

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from fastmcp import FastMCP
from dotenv import load_dotenv

load_dotenv()

# Initialize FastMCP Server
mcp = FastMCP(
    name="AutoApply-MCP",
    description="Autonomous Job Discovery, 4-Factor Selection Scoring, Live DOM Browser Automation & HR Outreach MCP Server"
)


@mcp.tool()
async def search_linkedin_jobs(
    search_role: str = "Junior Generative AI Engineer",
    location: str = "Bengaluru, India",
    results_wanted: int = 10,
    hours_old: int = 48
) -> str:
    """
    Search LinkedIn specifically for high-intent 0-1 year AI/ML roles:
    1. Runs python-jobspy strictly on site_name=['linkedin']
    2. Runs precision LinkedIn fresher hiring dorks
    3. Strictly filters out all 3+, 5+, 10+ year and Senior/Lead roles
    4. Evaluates every job using the 4-Factor Selection Probability Scorer
    5. Persists matches into SQLite database and returns ranked results
    """
    from modules.job_scout import search_linkedin_jobs_pipeline
    result = await search_linkedin_jobs_pipeline(
        search_role=search_role,
        location=location,
        results_wanted=results_wanted,
        hours_old=hours_old
    )
    return json.dumps(result, indent=2)


@mcp.tool()
async def search_all_job_portals(
    search_role: str = "Generative AI Engineer",
    location: str = "Bengaluru, India",
    portals: Optional[List[str]] = None,
    results_wanted: int = 15
) -> str:
    """
    Multi-portal discovery querying LinkedIn, Indeed, Naukri, Foundit, and AICTE Govt portals.
    Scores each discovered job against candidate profile and returns ranked matches.
    """
    from modules.job_scout import search_all_portals_pipeline
    result = await search_all_portals_pipeline(
        search_role=search_role,
        location=location,
        portals=portals,
        results_wanted=results_wanted
    )
    return json.dumps(result, indent=2)


@mcp.tool()
async def discover_jobs(
    search_role: str = "Generative AI Engineer",
    location: str = "Bengaluru, India",
    results_wanted: int = 10
) -> str:
    """
    Primary scout orchestration tool:
    Runs multi-board scraping (JobSpy + DuckDuckGo dorks), evaluates all roles with
    Selection Probability Scorer, and saves high matches into SQLite jobs_ledger.
    """
    from modules.job_scout import run_live_scout_and_score
    result = await run_live_scout_and_score(
        search_roles=[search_role],
        locations=[location]
    )
    return json.dumps(result, indent=2)


@mcp.tool()
async def get_top_ranked_jobs(
    min_score: float = 78.0,
    limit: int = 10
) -> str:
    """
    Fetches the highest-probability matched jobs from the SQLite ledger (jobs_ledger),
    complete with their 4-factor scoring breakdown, tailored pitch, and direct apply link.
    """
    from db.database import get_all_jobs
    all_jobs = get_all_jobs()
    filtered = [j for j in all_jobs if (j.get("selection_score") or 0) >= min_score]
    filtered.sort(key=lambda x: x.get("selection_score", 0), reverse=True)
    return json.dumps(filtered[:limit], indent=2)


@mcp.tool()
async def score_job_against_resume(
    title: str,
    company: str,
    description: str,
    date_posted: str = "Recently",
    job_url: str = ""
) -> str:
    """
    Evaluates a specific job posting against candidate_profile.json using 4-factor scoring:
    Tech Stack Overlap (40%), Experience Fit (30%), Posting Freshness (15%), ATS Friction (15%).
    Outputs Selection Probability (0-100%), matching projects, and a tailored pitch.
    """
    from modules.selection_scorer import score_job
    job_data = {
        "title": title,
        "company": company,
        "description": description,
        "date_posted": date_posted,
        "job_url": job_url
    }
    score = await score_job(job_data)
    return json.dumps(score.model_dump(), indent=2)


@mcp.tool()
async def run_live_dom_auto_apply(job_id: str, headless: bool = False) -> str:
    """
    Launches Chromium browser, traverses DOM and nested ATS iframes, stamps data-agent-id tags,
    fills candidate form fields, attaches Resume@Sept.pdf, and safely pauses at Human Review Gate.
    """
    from modules.live_dom_applier import apply_to_job
    result = await apply_to_job(job_id, headless=headless)
    return json.dumps(result, indent=2)


@mcp.tool()
async def find_and_email_hr(job_id: str) -> str:
    """
    Discovers recruiters on LinkedIn, generates a hyper-tailored email pitch highlighting
    candidate's open-source project proofs (ArthaLens / Samvaad AI), and stages cold outreach.
    """
    from modules.hr_outreach import discover_and_draft_outreach_for_job
    result = discover_and_draft_outreach_for_job(job_id)
    return json.dumps(result, indent=2)


@mcp.tool()
async def get_pipeline_summary() -> str:
    """
    Returns real-time analytics on discovered jobs, high-odds matches, submitted applications,
    paused reviews, and verified HR cold outreach records.
    """
    from db.database import get_pipeline_stats
    stats = get_pipeline_stats()
    return json.dumps(stats, indent=2)


@mcp.tool()
async def verify_database_links_freshness() -> str:
    """
    Audits every single job in the SQLite ledger against live web responses.
    Verifies that HTTP response is 200 and checks for closure/expiration markers
    (e.g., 'no longer accepting applications', 'closed', '404').
    Instantly purges any dead, expired, or non-tech jobs from the ledger.
    """
    from db.database import SessionLocal, JobPosting
    from modules.url_validator import batch_validate_jobs, IRRELEVANT_TITLES
    db = SessionLocal()
    jobs = db.query(JobPosting).all()
    job_dicts = [j.to_dict() for j in jobs]
    validated = await batch_validate_jobs(job_dicts, concurrency=10)

    purged_ids = []
    for j in validated:
        title_lower = j.get("title", "").lower()
        if any(bad in title_lower for bad in IRRELEVANT_TITLES) or not j.get("is_link_active"):
            purged_ids.append(j["job_id"])

    if purged_ids:
        db.query(JobPosting).filter(JobPosting.job_id.in_(purged_ids)).delete(synchronize_session=False)
        db.commit()

    remaining = db.query(JobPosting).count()
    db.close()
    return json.dumps({
        "status": "success",
        "total_audited": len(job_dicts),
        "purged_expired_or_dead": len(purged_ids),
        "verified_live_jobs_remaining": remaining
    }, indent=2)


if __name__ == "__main__":
    mcp.run()

