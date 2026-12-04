import re
from datetime import datetime, date, timedelta, timezone
from typing import Tuple, Optional, Dict, Any, List

def parse_structured_experience_range(exp_str: Optional[str]) -> Tuple[Optional[float], Optional[float]]:
    """
    Parses structured experience ranges like '0-1 Yrs', '0-2 Yrs', '4-8 Yrs', 'Fresher'.
    Returns (min_years, max_years).
    """
    if not exp_str or str(exp_str).strip().lower() in {"none", "nan"}:
        return None, None
    s = str(exp_str).strip().lower()
    if "fresher" in s:
        return 0.0, 1.0

    # Range pattern: 0-2 yrs, 4 to 8 years
    m_range = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(?:yrs?|years?)", s, re.I)
    if m_range:
        return float(m_range.group(1)), float(m_range.group(2))

    # Single bound: 3+ yrs, 5 years
    m_single = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:yrs?|years?)", s, re.I)
    if m_single:
        val = float(m_single.group(1))
        return val, val

    return None, None


def posting_time(value, now=None):
    now = now or datetime.now(timezone.utc)
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)

    text = str(value or "").strip().lower()
    if not text or text in {"none", "nan"}:
        return None
    if text in {"today", "just now", "just posted", "few hours ago"}:
        return now - timedelta(hours=2)
    if text == "yesterday":
        return now - timedelta(days=1)

    relative = re.search(r"(?:posted\s+)?(\d+)\s*(minutes?|hours?|days?|weeks?|months?)\s+ago", text)
    if relative:
        count, unit = relative.groups()
        seconds = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000}
        return now - timedelta(seconds=int(count) * seconds[unit.rstrip("s")])

    try:
        clean_text = text.replace("z", "+00:00")
        parsed = datetime.fromisoformat(clean_text)
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass

    date_match = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if date_match:
        y, m, d = map(int, date_match.groups())
        try:
            return datetime(y, m, d, tzinfo=timezone.utc)
        except ValueError:
            pass

    return None


def freshness_points(value, now=None):
    now = now or datetime.now(timezone.utc)
    posted = posting_time(value, now)
    if posted is None:
        text = str(value or "").strip().lower()
        if text in {"just posted", "today"}:
            return 26.0
        return 0.0  # Constraint: Unknown date scores 0, never awarded unearned freshness bonus
    if posted > now:
        return 0.0  # Future date scores 0
    hours = (now - posted).total_seconds() / 3600
    for limit, points in [(6, 28.5), (24, 25.0), (48, 22.0), (72, 19.0), (168, 14.0)]:
        if hours <= limit:
            return points
    return 10.0


def skill_present(skill, text):
    return bool(re.search(r"(?<!\w)" + re.escape(skill.lower()) + r"(?!\w)", text.lower()))


SKILL_ALIASES = {
    "Generative AI": ["generative ai", "genai", "gen ai"],
    "Large Language Models (LLM)": ["llm", "large language model", "prompt engineering", "nlp"],
    "Model Context Protocol (MCP)": ["model context protocol", "mcp", "fastmcp"],
    "Retrieval-Augmented Generation (RAG)": ["retrieval-augmented generation", "rag", "vector database", "qdrant", "pinecone"],
    "LoRA / QLoRA Fine-Tuning": ["lora", "qlora", "fine-tuning", "fine tuning", "peft"],
    "LangGraph": ["langgraph", "langgraph studio", "langchain"],
    "CrewAI": ["crewai", "multi-agent", "agentic", "autonomous agents"],
    "PyTorch": ["pytorch", "deep learning"],
    "Python": ["python", "python3", "fastapi"],
    "Scikit-Learn": ["scikit-learn", "sklearn", "machine learning"],
}


def matched_profile_skills(text, profile):
    matched = []
    core_skills = profile.get("core_skills", [])
    for skill in core_skills:
        from modules.opportunity_policy import ALIASES
        aliases = ALIASES.get(skill, [skill])
        if any(skill_present(alias, text) for alias in aliases):
            matched.append(skill)
    return list(dict.fromkeys(matched))


REJECTED_DOMAINS = (
    "ottoroles.com", "weekday.works", "nextknock.in", "aistartupjobs.com",
    "haystackapp.io", "myjobb.ai", "velza.com", "metaintro.com", "verticeshq.com",
    "abljobs.com", "thegenioprep.com", "qarera.com", "jobsbylevel.com", "landed.jobs",
    "nextraise.ai", "rezifi.com", "jobrxiv.org", "opentrain.ai", "urbanodx.com",
    "carbontalent.carbondatasolutions.com", "hirastra.com", "imdb.com", "5newsonline.com",
    "realtor.com", "support.esri.com", "learn.arcgis.com", "cloud.google.com",
    "aboutamazon.com", "chatgpt.com", "gemini.google.com", "openai.com", "perplexity.ai",
)

REJECTED_PATH_RE = re.compile(
    r"/(?:services?|insights?|white-papers?|topics?|think|learn|blog|news|articles?|tutorials?|hire-us|hire-[^/]+|industries|employee-spotlight)(?:/|$)"
    r"|/jobs/(?:[^/]+-)?jobs(?:-in-|/|$)"
    r"|/jobs/(?:locations|skills|country|category)/",
    re.I,
)


def is_valid_job_url(url: str) -> bool:
    """Strictly verifies if a URL is an actual job requisition and NOT a company root homepage."""
    url_clean = str(url or "").lower().strip()
    if not url_clean.startswith("http://") and not url_clean.startswith("https://") and not url_clean.startswith("file://"):
        return False
    if any(dom in url_clean for dom in REJECTED_DOMAINS):
        return False
    if not url_clean.startswith("file://") and REJECTED_PATH_RE.search(url_clean):
        return False

    homepages = [
        "https://openai.com", "https://openai.com/", "https://gemini.google.com", "https://chatgpt.com",
        "https://www.google.com", "https://google.com", "https://microsoft.com", "https://anthropic.com",
        "https://jobs.lever.co", "https://boards.greenhouse.io", "https://jobs.ashbyhq.com",
        "https://naukri.com", "https://www.naukri.com", "https://indeed.com", "https://in.indeed.com"
    ]
    if any(url_clean == hp or url_clean == hp + "/" for hp in homepages):
        return False

    valid_indicators = [
        "linkedin.com/jobs/view", "in.indeed.com/viewjob", "indeed.com/viewjob",
        "lever.co/", "boards.greenhouse.io/", "job-boards.greenhouse.io/", "jobs.ashbyhq.com/",
        "/jobs/", "/job/", "/careers/", "/position/", "/requisition/",
        "/apply", "workable.com/", "naukri.com/job-listings", "foundit.in/job",
        "remote-jobs/", "remotive.com", "remoteok.com",
        "scripts/ats_test_form.html", "live_ats_form.html"
    ]
    return any(ind in url_clean for ind in valid_indicators)


def eligibility(job: Dict[str, Any], profile: Dict[str, Any]) -> Tuple[bool, str, Optional[float]]:
    from modules.opportunity_policy import assess_opportunity
    assessment = assess_opportunity(job, profile)
    reason = assessment['summary']
    if assessment['status'] == 'ELIGIBLE' and assessment['experience_evidence']:
        reason += ' Experience source: ' + assessment['experience_evidence'][0]['quote']
    return assessment['status'] == 'ELIGIBLE', reason, assessment['minimum_experience']
