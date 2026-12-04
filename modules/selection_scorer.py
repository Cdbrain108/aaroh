import os
import sys
import re
import json
import asyncio
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from dotenv import load_dotenv
load_dotenv()

CANDIDATE_PATH = os.path.join(BASE_DIR, "config", "candidate_profile.json")


def load_candidate_profile() -> Dict[str, Any]:
    if os.path.exists(CANDIDATE_PATH):
        try:
            with open(CANDIDATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[Scorer] Error loading candidate_profile.json: {e}")
    return {}


class JobSelectionScore(BaseModel):
    freshness_score: float = Field(..., description="Score 0-30 based on true recency of job posting")
    experience_fit_score: float = Field(..., description="Score 0-25 based on match with 0-1 years / fresher")
    stack_overlap_score: float = Field(..., description="Score 0-30 based on overlap with core skills")
    friction_score: float = Field(..., description="Score 0-15 based on ATS friction")
    fit_score: float = Field(..., description="Total combined fit score 0-100")
    selection_probability: float = Field(..., description="Calibrated fit score")
    matched_skills: List[str] = Field(default_factory=list, description="Skills present in both resume and posting")
    matching_projects: List[str] = Field(default_factory=list, description="Candidate portfolio projects matching job requirements")
    tailored_pitch: str = Field(..., description="Contextual tailored pitch highlighting relevant projects")
    recommended_status: str = Field(..., description="READY_TO_APPLY or SKIPPED_LOW_ODDS")
    missing_skills: List[str] = Field(default_factory=list, description="Stack gaps to be aware of")
    crackability: str = Field(..., description="PERFECTLY_CRACKABLE, CRACKABLE_WITH_PREP, or AVOID_SENIOR_TRAP")
    gap_analysis: str = Field(default="", description="Summary of candidate strengths vs posting requirements")
    reasoning: str = Field(default="", description="Detailed score explanation")


def deterministic_score(job_data: Dict[str, Any], profile: Dict[str, Any]) -> JobSelectionScore:
    from modules.job_policy import eligibility, freshness_points, matched_profile_skills, skill_present, SKILL_ALIASES
    text = f"{job_data.get('title', '')} {job_data.get('description', '')}"
    eligible, reason, minimum = eligibility(job_data, profile)
    freshness = freshness_points(job_data.get("date_posted"))
    matched = matched_profile_skills(text, profile)

    # Invariant: If there are ZERO matched skills, role has zero stack overlap and zero friction allowance
    if not matched:
        stack = 0.0
        friction = 0.0
        experience = 0.0
        total = 0.0
        status = "SKIPPED_LOW_ODDS"
        crackability = "AVOID_SENIOR_TRAP" if not eligible else "CRACKABLE_WITH_PREP"
        return JobSelectionScore(
            freshness_score=0.0,
            experience_fit_score=0.0,
            stack_overlap_score=0.0,
            friction_score=0.0,
            fit_score=0.0,
            selection_probability=0.0,
            matched_skills=[],
            matching_projects=[],
            tailored_pitch="Zero direct technical skill alignment with candidate portfolio.",
            recommended_status="SKIPPED_LOW_ODDS",
            missing_skills=[],
            crackability=crackability,
            gap_analysis=f"Ineligible/Unrelated role. {reason}",
            reasoning="Role has zero overlapping AI/ML/Python skills with candidate verified profile."
        )

    # Stack overlap: 5 points per matched skill up to max 30.0 (no arbitrary 15-point baseline)
    stack = min(30.0, float(len(matched) * 5.0))

    is_fresher_title = bool(re.search(r"\b(fresher|intern|junior|graduate|trainee|associate|0-1|entry)\b", str(job_data.get("title", "")), re.I))
    experience = 25.0 if eligible and (minimum is not None or is_fresher_title) else (15.0 if eligible else 0.0)

    url = str(job_data.get("job_url", "")).lower()
    friction = 14.0 if any(host in url for host in ["lever.co", "greenhouse.io", "ashbyhq.com"]) else 8.5 if "workday" in url else 11.0

    projects = []
    for project in profile.get("portfolio_projects", []):
        project_text = str(project.get("tech_stack", ""))
        if any(any(skill_present(alias, project_text) for alias in SKILL_ALIASES.get(skill, [skill])) for skill in matched):
            projects.append(project.get("name", ""))

    known_text = " ".join(profile.get("core_skills", [])) + " " + " ".join(str(p.get("tech_stack", "")) for p in profile.get("portfolio_projects", []))
    possible_gaps = ["Docker", "Kubernetes", "Redis", "Celery", "AWS", "LangSmith", "Ragas", "Qdrant", "Pinecone", "Milvus", "PostgreSQL", "TypeScript", "MLflow"]
    missing = [skill for skill in possible_gaps if skill_present(skill, text) and not skill_present(skill, known_text)]

    total = round(min(100.0, freshness + experience + stack + friction), 1) if eligible else 0.0
    status = "READY_TO_APPLY" if total >= 60.0 and eligible else "SKIPPED_LOW_ODDS"
    crackability = "AVOID_SENIOR_TRAP" if not eligible else "CRACKABLE_WITH_PREP" if missing or total < 78 else "PERFECTLY_CRACKABLE"

    pitch = (f"My hands-on work on {', '.join(projects[:2])} directly demonstrates {', '.join(matched[:4])}. "
             f"I would welcome the opportunity to discuss how this experience fits the {job_data.get('title', 'role')} requisition.") if projects else str(profile.get("custom_answers", {}).get("why_join", ""))

    reasoning = f"Fit {total}/100; freshness {freshness}/30; experience {experience}/25; stack overlap {stack}/30; ATS friction {friction}/15. {reason}."
    return JobSelectionScore(
        freshness_score=freshness,
        experience_fit_score=experience,
        stack_overlap_score=stack,
        friction_score=friction,
        fit_score=total,
        selection_probability=total,
        matched_skills=matched,
        matching_projects=projects,
        tailored_pitch=pitch,
        recommended_status=status,
        missing_skills=missing,
        crackability=crackability,
        gap_analysis=reason + (". Prepare: " + ", ".join(missing) if missing else ""),
        reasoning=reasoning
    )


async def query_multi_provider_llm(messages: List[Dict[str, str]], *, max_tokens=150, timeout=4.0, configured_first=False) -> Optional[str]:
    import httpx
    providers = [
        {
            "name": "Groq Router",
            "url": os.getenv("ROUTER_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions",
            "key": os.getenv("ROUTER_KEY_1", "").strip(),
            "model": os.getenv("ROUTER_MODEL", "llama-3.3-70b-versatile"),
            "headers": {"Content-Type": "application/json"}
        },
        {
            "name": "InceptionLabs",
            "url": os.getenv("INCEPTION_BASE_URL", "https://api.inceptionlabs.ai/v1") + "/chat/completions",
            "key": os.getenv("INCEPTION_API_KEY", "").strip(),
            "model": os.getenv("INCEPTION_MODEL", "mercury-2"),
            "headers": {"Content-Type": "application/json"}
        }
    ]

    if configured_first and os.getenv("LLM_API_KEY") and os.getenv("LLM_BASE_URL", "").startswith("https://") and os.getenv("LLM_MODEL"):
        providers.insert(0, {"url": os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
                             "key": os.environ["LLM_API_KEY"], "model": os.environ["LLM_MODEL"],
                             "headers": {"Content-Type": "application/json"}})
    attempted = set()
    for p in providers:
        if not p["key"]:
            continue
        identity = (p["url"], p["model"], p["key"])
        if identity in attempted:
            continue
        attempted.add(identity)
        try:
            headers = dict(p["headers"])
            headers["Authorization"] = f"Bearer {p['key']}"
            payload = {
                "model": p["model"],
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": max_tokens
            }
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(p["url"], json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        return choices[0].get("message", {}).get("content", "").strip()
        except Exception:
            continue
    return None


async def score_job(job_data: Dict[str, Any]) -> JobSelectionScore:
    profile = load_candidate_profile()
    deterministic_res = deterministic_score(job_data, profile)

    if deterministic_res.recommended_status != "READY_TO_APPLY":
        return deterministic_res

    messages = [
        {
            "role": "system",
            "content": (
                "You are an expert technical AI recruiter. Given a candidate's portfolio projects and a target job description, "
                "write a compelling 2-sentence tailored pitch in the first person explaining specifically why the candidate's "
                "provided projects support their fit. Use only the supplied candidate facts; do not invent projects, tenure, or skills. "
                "Output ONLY the 2 sentences, no preamble."
            )
        },
        {
            "role": "user",
            "content": (
                f"Candidate Projects: {json.dumps(profile.get('portfolio_projects', []))}\n"
                f"Candidate Skills: {', '.join(profile.get('core_skills', []))}\n\n"
                f"Job Title: {job_data.get('title')}\n"
                f"Company: {job_data.get('company')}\n"
                f"Description: {job_data.get('description', '')[:500]}"
            )
        }
    ]

    llm_pitch = await query_multi_provider_llm(messages)
    if llm_pitch and len(llm_pitch) > 30:
        deterministic_res.tailored_pitch = llm_pitch.strip('"\n ')

    return deterministic_res
