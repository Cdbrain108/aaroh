"""Deterministic eligibility gating, multi-clock recency, and 100-pt evidence scoring."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from aaroh.ats_adapters import extract_experience_bounds
from aaroh.models import EligibilityBucket, MatchBreakdown, NormalizedPosting, ProfileInput
from aaroh.resume import extract_skills_from_resume, find_resume_evidence, skill_in_text

POLICY_VERSION = "aaroh-policy-v1"
MATCHER_VERSION = "aaroh-matcher-v2"

_SIM_STOP = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "into",
    "is", "it", "of", "on", "or", "our", "that", "the", "their", "this", "to", "we", "will",
    "with", "you", "your", "team", "work", "role", "company", "build", "building", "using",
    "experience", "years", "year", "strong", "skills", "good", "required", "responsibilities",
})
_SIM_SYNONYMS: dict[str, tuple[str, ...]] = {
    "genai": ("generative", "llm", "llms", "gpt", "transformer"),
    "generative": ("genai", "llm", "llms"),
    "llm": ("llms", "genai", "generative", "language", "transformer", "transformers"),
    "rag": ("retrieval", "vector", "faiss", "qdrant", "pinecone", "chromadb", "embeddings"),
    "retrieval": ("rag", "vector", "faiss", "qdrant", "embeddings"),
    "agentic": ("agent", "agents", "langgraph", "crewai", "autogen", "mcp"),
    "langgraph": ("langchain", "agentic", "agents", "workflow"),
    "mcp": ("fastmcp", "protocol", "agentic", "tools"),
    "lora": ("qlora", "peft", "finetuning", "tuning"),
    "fresher": ("graduate", "entry", "intern", "internship", "junior", "trainee", "associate"),
    "ml": ("machine", "learning", "pytorch", "tensorflow", "scikit"),
    "ai": ("artificial", "intelligence", "ml", "genai", "llm"),
}

TITLE_MODIFIERS = {"senior", "sr", "junior", "jr", "staff", "principal", "lead", "remote", "hybrid"}
SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|chief|architect|vice[- ]president|[aes]?vp)\b"
    r"|\b(?:engineer|developer|sde|swe|mle|scientist)\s*(?:[-–—]\s*)?(?:ii|iii|iv|v|[2-9])\b",
    re.I,
)
ENTRY_TITLE_RE = re.compile(r"\b(fresher|intern(?:ship)?|junior|jr\.?|graduate|trainee|associate|entry[- ]level|0-1)\b", re.I)

REGION_GROUPS: list[list[str]] = [
    ["India", "Bengaluru", "Bangalore", "Hyderabad", "Pune", "Mumbai", "Chennai", "Delhi", "Noida", "Gurugram"],
    ["United States", "USA", "US"],
    ["United Kingdom", "UK", "London"],
    ["Canada"],
    ["Europe", "European Union", "EU", "Germany", "France", "Spain", "Netherlands", "Poland"],
    ["Australia"],
    ["Singapore"],
    ["United Arab Emirates", "UAE", "Dubai"],
]


def _term_match(term: str, text: str) -> bool:
    if not term:
        return False
    # Handle Bengaluru <-> Bangalore equivalence automatically
    variants = [term]
    if term.strip().lower() in {"bengaluru", "bangalore"}:
        variants = ["Bengaluru", "Bangalore"]
    for v in variants:
        escaped = re.sub(r"\s+", r"\\s+", re.escape(v.strip().lower()))
        if re.search(r"(?<![\w+#])" + escaped + r"(?![\w+#])", (text or "").lower()):
            return True
    return False


def _detect_regions(text: str) -> list[int]:
    return [idx for idx, group in enumerate(REGION_GROUPS) if any(_term_match(place, text) for place in group)]


def evaluate_location(location: str, description: str, preferred_locations: list[str]) -> tuple[str, str]:
    """Classify location & remote eligibility while preventing US-only false positives."""
    if not preferred_locations:
        return "any", "No location filter configured."
    loc = (location or "").strip()
    combined = f"{loc}\n{description or ''}"
    if re.search(r"\b(?:us|u\.?s\.?|united states|uk|eu|canada|singapore)\s+(?:citizens?|residents?)\s+only\b", combined, re.I) or re.search(
        r"\b(?:must|only)\s+(?:be|already)?\s*(?:based|reside|resident|located|authorized to work)\s+in\s+(?:the\s+)?(?:us|usa|united states|uk|eu|canada|singapore)\b",
        combined,
        re.I,
    ) or re.search(r"\banywhere\s+(?:in|within)\s+(?:the\s+)?(?:us|usa|united states|uk|eu|canada)\b", combined, re.I):
        pref_regs = {r for p in preferred_locations for r in _detect_regions(p)}
        if 0 in pref_regs:  # India candidate
            return "mismatch", "Role restricts residence or work authorization outside India."

    if not loc:
        return "unknown", "Location is undisclosed."

    if any(_term_match(pref, loc) for pref in preferred_locations):
        return "matches", f"Location '{loc}' matches candidate preference."

    loc_regions = _detect_regions(loc)
    pref_regions = {r for p in preferred_locations for r in _detect_regions(p)}

    if not loc_regions and re.search(r"\b(?:worldwide|anywhere)\b", loc, re.I) and not re.search(r"\banywhere\s+(?:in|within)\b", loc, re.I):
        return "matches", "Worldwide remote role matches preference."

    if re.search(r"\bremote\b", loc, re.I) and not loc_regions:
        return "unknown", "Remote country scope is not specified."

    if loc_regions and pref_regions and all(r not in pref_regions for r in loc_regions):
        return "mismatch", f"Location '{loc}' is outside preferred region."

    return "unknown", "Location eligibility could not be confirmed."


def evaluate_pay(posting: NormalizedPosting, profile: ProfileInput) -> tuple[str, str]:
    if profile.minimum_pay is None:
        return "any", ""
    if (
        posting.pay_min is None
        or posting.pay_max is None
        or (posting.pay_currency or "").upper() != profile.currency.upper()
        or (posting.pay_period or "").lower() not in {"year", "yearly", "annual"}
    ):
        return "unknown", "Comparable annual pay undisclosed"
    if posting.pay_max < profile.minimum_pay:
        return "below-minimum", f"Max pay {posting.pay_currency} {posting.pay_max:,.0f} is below minimum {profile.minimum_pay:,.0f}"
    if posting.pay_min >= profile.minimum_pay:
        return "meets-minimum", ""
    return "range-overlaps", f"Pay range overlaps minimum {profile.currency} {profile.minimum_pay:,.0f}"


def evaluate_recency(posted_at: str | None, lookback_days: int, priority_hours: int, now: datetime | None = None) -> tuple[str, str | None]:
    if not posted_at:
        return "unknown", "Posted date unknown"
    try:
        dt = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return "unknown", "Posted date unparseable"
    ref = now or datetime.now(timezone.utc)
    hours = (ref - dt).total_seconds() / 3600.0
    if hours < 0:
        return "unknown", "Posted date is in the future"
    if hours <= priority_hours:
        return "priority_72h", None
    if hours <= lookback_days * 24:
        return "within_7d", None
    return "older", f"Posted older than {lookback_days} days"


def _role_alignment(title: str, roles: list[str], resume_text: str) -> tuple[float, str]:
    if not roles:
        if not resume_text:
            return 0.0, "any"
        main = re.split(r"[,/|()–—]", title.lower(), maxsplit=1)[0]
        words = [w for w in re.findall(r"[\w+#]{2,}", main) if w not in TITLE_MODIFIERS]
        if len(words) > 1 and _term_match(" ".join(words), resume_text):
            return 1.0, "matches"
        return 0.0, "none"
    for r in roles:
        if _term_match(r, title):
            return 1.0, "matches"
    best = 0.0
    for r in roles:
        words = re.findall(r"[\w+#]{2,}", r.lower())
        if len(words) >= 2:
            overlap = sum(1 for w in words if _term_match(w, title))
            best = max(best, (overlap / len(words)) * 0.75)
    return best, "partial" if best > 0 else "none"


def _sim_tokens(text: str, *, expand: bool = True) -> dict[str, float]:
    words = [w for w in re.findall(r"[a-z0-9+#.-]{2,}", (text or "").lower()) if w not in _SIM_STOP and not w.isdigit()]
    weights: dict[str, float] = {}
    for idx, w in enumerate(words):
        weights[w] = weights.get(w, 0.0) + 1.0
        if idx + 1 < len(words):
            bg = f"{w}_{words[idx + 1]}"
            weights[bg] = weights.get(bg, 0.0) + 1.2
        if expand and w in _SIM_SYNONYMS:
            for syn in _SIM_SYNONYMS[w]:
                weights[syn] = max(weights.get(syn, 0.0), 0.55)
    return weights


def prepare_similarity_source(source_text: str, *, source_boost: str = "") -> tuple[dict[str, float], float]:
    """Pre-tokenize source/profile text and its L2 norm once for batch JD similarity scoring."""
    src = _sim_tokens(f"{source_text}\n{source_boost}\n{source_boost}", expand=True)
    norm_s = math.sqrt(sum(min(v, 4.0) ** 2 for v in src.values())) if src else 0.0
    return src, norm_s


def prepare_profile_similarity(profile: ProfileInput, query: str = "") -> tuple[dict[str, float], float]:
    """Build a reusable similarity vector for candidate roles, skills, portfolio projects, and résumé."""
    proj_text = "\n".join(
        f"{p.get('name', '')} {p.get('tech_stack', '')} {p.get('impact_summary', '')}"
        for p in (getattr(profile, "portfolio_projects", []) or [])
    )
    src_core = f"{' '.join(profile.roles)}\n{' '.join(profile.skills)}\n{proj_text}\n{profile.resume_text[:4500]}"
    return prepare_similarity_source(src_core, source_boost=query)


def compute_text_similarity(
    source_text: str,
    target_title: str,
    target_body: str,
    *,
    source_boost: str = "",
    precomputed_src: tuple[dict[str, float], float] | None = None,
) -> float:
    """Weighted cosine similarity (0-100%) between candidate/query semantics and full JD."""
    src, norm_s = precomputed_src if precomputed_src is not None else prepare_similarity_source(source_text, source_boost=source_boost)
    tgt_title = _sim_tokens(target_title, expand=False)
    tgt_body = _sim_tokens(target_body, expand=True)
    tgt: dict[str, float] = dict(tgt_body)
    for k, v in tgt_title.items():
        tgt[k] = tgt.get(k, 0.0) + v * 2.2
    if not src or not tgt:
        return 0.0
    common = set(src.keys()) & set(tgt.keys())
    if not common:
        return 0.0
    dot = sum(min(src[k], 4.0) * min(tgt[k], 4.0) for k in common)
    norm_t = math.sqrt(sum(min(v, 4.0) ** 2 for v in tgt.values()))
    if norm_s <= 0 or norm_t <= 0:
        return 0.0
    raw = dot / (norm_s * norm_t)
    tgt_sum = sum(min(v, 4.0) for v in tgt.values())
    tgt_overlap = sum(min(src[k], min(tgt[k], 4.0)) for k in common)
    tgt_cov = (tgt_overlap / tgt_sum) if tgt_sum > 0 else 0.0
    return round(min(100.0, (raw * 170.0) + (tgt_cov * 55.0)), 1)


def compute_jd_similarity(
    profile: ProfileInput,
    title: str,
    description: str,
    query: str = "",
    *,
    precomputed_src: tuple[dict[str, float], float] | None = None,
) -> float:
    """Compute similarity between candidate's resume, portfolio projects, skills, roles & full JD."""
    src_vec = precomputed_src if precomputed_src is not None else prepare_profile_similarity(profile, query=query)
    return compute_text_similarity("", title, description, precomputed_src=src_vec)


def extract_jd_highlights(title: str, description: str, matched_skills: list[str], limit: int = 5) -> list[str]:
    """Pull key requirement/stack sentences verbatim from full JD text."""
    lines = [seg.strip() for seg in re.split(r"\r?\n|(?<=[.!?])\s+", description or "") if 22 <= len(seg.strip()) <= 260]
    scored: list[tuple[int, str]] = []
    req_re = re.compile(r"\b(require|must|experience|years?|yrs?|fresher|intern|graduate|skills?|proficient|build|design|rag|llm|python|langgraph|pytorch|fastapi)\b", re.I)
    for line in lines:
        hits = sum(1 for s in matched_skills if skill_in_text(s, line))
        cues = len(req_re.findall(line))
        if hits or cues >= 2:
            scored.append((hits * 3 + cues, line))
    scored.sort(key=lambda item: item[0], reverse=True)
    out: list[str] = []
    for _, line in scored:
        if line not in out:
            out.append(line)
        if len(out) >= limit:
            break
    return out


def match_portfolio_projects(
    job_text: str,
    matched_skills: list[str],
    portfolio_projects: list[dict[str, str]],
    resume_text: str = "",
) -> tuple[list[str], str]:
    """Identify candidate portfolio projects relevant to the posting and compose a concise evidence pitch."""
    matched_projects: list[str] = []
    for proj in portfolio_projects or []:
        name = str(proj.get("name") or "").strip()
        if not name:
            continue
        proj_text = f"{name}\n{proj.get('tech_stack', '')}\n{proj.get('impact_summary', '')}"
        has_overlap = any(skill_in_text(s, proj_text) and skill_in_text(s, job_text) for s in matched_skills)
        if not has_overlap:
            keywords = re.findall(r"[A-Za-z0-9+#.-]{3,}", proj_text.lower())
            has_overlap = any(
                kw in {"langgraph", "faiss", "qdrant", "rag", "lora", "mcp", "fastapi", "crewai", "pandas", "plotly", "docker"}
                and _term_match(kw, job_text)
                for kw in keywords
            )
        if has_overlap:
            matched_projects.append(name)

    if not matched_projects and resume_text:
        for line in resume_text.splitlines():
            low = line.lower()
            if any(marker in low for marker in ("artha lens", "argus", "samvaad", "project")):
                if any(skill_in_text(s, line) for s in matched_skills):
                    matched_projects.append(line.strip()[:80])

    skills_part = ", ".join(matched_skills[:4]) if matched_skills else "core Python/AI stack"
    if matched_projects:
        pitch = f"Aligns on {skills_part}; demonstrated via {', '.join(matched_projects[:2])}."
    else:
        pitch = f"Matches {skills_part} from verified candidate background."
    return matched_projects[:4], pitch


def evaluate_posting(
    posting: NormalizedPosting,
    profile: ProfileInput,
    *,
    now: datetime | None = None,
) -> MatchBreakdown:
    """Deterministically evaluate eligibility, score (0-100), evidence, and unknowns."""
    resume_skills = extract_skills_from_resume(profile.resume_text)
    all_skills = list(dict.fromkeys([*profile.skills, *resume_skills]))
    job_text = f"{posting.title}\n{posting.description}"

    matched_skills = [s for s in all_skills if skill_in_text(s, job_text)]
    resume_backed = [s for s in matched_skills if s in resume_skills or skill_in_text(s, profile.resume_text)]
    preferred_only = [s for s in ("Docker", "Kubernetes", "LangSmith", "Ragas", "Qdrant", "PostgreSQL", "AWS", "MLflow") if skill_in_text(s, job_text) and s not in all_skills]
    matching_projects, tailored_pitch = match_portfolio_projects(
        job_text,
        matched_skills,
        getattr(profile, "portfolio_projects", []) or [],
        profile.resume_text,
    )

    role_ratio, role_verdict = _role_alignment(posting.title, profile.roles, profile.resume_text)
    loc_verdict, loc_reason = evaluate_location(posting.location, posting.description, profile.locations)
    pay_verdict, pay_reason = evaluate_pay(posting, profile)

    if profile.workplace == "any":
        work_verdict = "any"
    elif posting.work_mode == "unknown":
        work_verdict = "unknown"
    elif posting.work_mode == profile.workplace:
        work_verdict = "matches"
    else:
        work_verdict = "mismatch"

    recency_bucket, recency_unknown = evaluate_recency(
        posting.posted_at, profile.lookback_days, profile.priority_hours, now=now
    )

    # Experience eligibility — always deep-scan full JD if ATS adapter left experience_min_years unset
    eff_min_exp = posting.experience_min_years
    jd_exp_quote = posting.experience_raw or ""
    if eff_min_exp is None and posting.description:
        parsed_min, _parsed_max, parsed_quote = extract_experience_bounds(f"{posting.title}\n{posting.description}")
        if parsed_min is not None:
            eff_min_exp = parsed_min
            jd_exp_quote = parsed_quote or jd_exp_quote

    exp_ineligible = False
    exp_unknown = False
    exp_reason = ""
    fresher_fit: str = "undisclosed"
    if SENIOR_TITLE_RE.search(posting.title) and profile.max_experience_years <= 2.0 and not ENTRY_TITLE_RE.search(posting.title):
        exp_ineligible = True
        fresher_fit = "experienced_only"
        exp_reason = f"Seniority in title '{posting.title}' exceeds target {profile.max_experience_years:g} yrs."
    elif eff_min_exp is not None:
        if eff_min_exp > profile.max_experience_years:
            exp_ineligible = True
            fresher_fit = "experienced_only"
            exp_reason = f"JD requires minimum {eff_min_exp:g} yrs (target max {profile.max_experience_years:g} yrs)."
        else:
            fresher_fit = "fresher_match"
    else:
        if ENTRY_TITLE_RE.search(posting.title):
            fresher_fit = "fresher_match"
        else:
            exp_unknown = True

    jd_sim = compute_jd_similarity(profile, posting.title, posting.description)
    if all_skills:
        skill_cov = min(1.0, ((len(matched_skills) * 0.85) + (len(resume_backed) * 0.25)) / max(1, min(len(all_skills), 6)))
    else:
        skill_cov = 0.0
    similarity_score = round(min(100.0, (jd_sim * 0.55) + (skill_cov * 32.0) + (role_ratio * 18.0)), 1)
    if exp_ineligible:
        similarity_score = round(min(similarity_score, 39.0), 1)
    jd_highlights = extract_jd_highlights(posting.title, posting.description, matched_skills, limit=5)
    if jd_exp_quote and jd_exp_quote not in jd_highlights:
        jd_highlights = [jd_exp_quote, *jd_highlights[:4]]

    # Unknowns & Eligibility determination
    unknowns: list[str] = []
    if loc_verdict == "unknown":
        unknowns.append(loc_reason)
    if work_verdict == "unknown":
        unknowns.append("Work arrangement undisclosed")
    if pay_verdict == "unknown" and profile.minimum_pay is not None:
        unknowns.append(pay_reason)
    if pay_verdict == "range-overlaps":
        unknowns.append(pay_reason)
    if exp_unknown:
        unknowns.append("Required years of experience not stated")
    if recency_unknown:
        unknowns.append(recency_unknown)
    if posting.snapshot_completeness != "complete":
        unknowns.append("Source snapshot was partial or unverified")

    ineligible_reasons: list[str] = []
    if loc_verdict == "mismatch":
        ineligible_reasons.append(loc_reason)
    if work_verdict == "mismatch":
        ineligible_reasons.append(f"Work mode '{posting.work_mode}' mismatches requested '{profile.workplace}'.")
    if pay_verdict == "below-minimum":
        ineligible_reasons.append(pay_reason)
    if exp_ineligible:
        ineligible_reasons.append(exp_reason)
    if not matched_skills and role_ratio == 0.0 and not posting.imported:
        ineligible_reasons.append("No matching skills or target role alignment.")

    if ineligible_reasons:
        eligibility = EligibilityBucket.INELIGIBLE
        reasons = ineligible_reasons
    elif unknowns or posting.imported:
        eligibility = EligibilityBucket.REVIEW_NEEDED
        reasons = unknowns if unknowns else ["Imported portal listing awaiting official employer verification."]
    else:
        eligibility = EligibilityBucket.ELIGIBLE
        reasons = ["All target role, skill, location, and experience checks verified."]

    # 100-point scoring breakdown (40 + 20 + 20 + 15 + 5 = 100)
    if all_skills:
        skill_pts = min(40.0, round(((len(matched_skills) * 32.0) + (len(resume_backed) * 8.0)) / max(1, min(len(all_skills), 6)), 1))
    else:
        skill_pts = 0.0
    role_pts = round(role_ratio * 20.0, 1)
    exp_pts = 0.0 if exp_ineligible else (10.0 if exp_unknown else 20.0)
    loc_pts = 10.0 if loc_verdict in {"matches", "any"} else 0.0
    work_pts = 5.0 if work_verdict in {"matches", "any"} else 0.0
    loc_work_pts = loc_pts + work_pts
    pref_pts = 5.0 if matched_skills and not preferred_only else (2.5 if matched_skills else 0.0)

    raw_total = skill_pts + role_pts + exp_pts + loc_work_pts + pref_pts
    if eligibility == EligibilityBucket.INELIGIBLE:
        score = 0
    else:
        score = int(round(min(100.0, raw_total)))

    known_dimensions = [
        loc_verdict != "unknown",
        work_verdict != "unknown" if profile.workplace != "any" else True,
        not exp_unknown,
        recency_bucket != "unknown",
        pay_verdict != "unknown" if profile.minimum_pay is not None else True,
    ]
    coverage = round(sum(1 for x in known_dimensions if x) / len(known_dimensions), 2)
    resume_snippets = find_resume_evidence(profile.resume_text, resume_backed or matched_skills, limit=4)

    return MatchBreakdown(
        eligibility=eligibility,
        eligibility_reasons=reasons,
        score=score,
        similarity_score=similarity_score,
        fresher_fit=fresher_fit,  # type: ignore[arg-type]
        jd_experience_evidence=jd_exp_quote,
        jd_highlights=jd_highlights,
        known_evidence_coverage=coverage,
        required_skill_points=skill_pts,
        role_points=role_pts,
        experience_points=exp_pts,
        location_work_points=loc_work_pts,
        preferred_skill_points=pref_pts,
        matched_skills=matched_skills,
        resume_backed_skills=resume_backed,
        missing_skills=preferred_only,
        matching_projects=matching_projects,
        tailored_pitch=tailored_pitch,
        unknowns=unknowns,
        resume_evidence=resume_snippets,
        posting_evidence=posting.quotes[:6],
        recency_bucket=recency_bucket,  # type: ignore[arg-type]
        location_verdict=loc_verdict,
        work_mode_verdict=work_verdict,
        pay_verdict=pay_verdict,
        explanation=f"{posting.title} at {posting.company}: score {score}/100, JD similarity {similarity_score:.0f}% ({eligibility.value}).",
        explanation_route="local_evidence_templates",
    )


def sort_ranked_jobs(jobs: list[dict[str, Any]], *, sort_by: str = "default") -> list[dict[str, Any]]:
    """Stable sort: supports default 72h priority OR JD+Profile similarity ranking."""
    elig_rank = {"eligible": 0, "review_needed": 1, "ineligible": 2}
    rec_rank = {"priority_72h": 0, "within_7d": 1, "unknown": 2, "older": 3}
    fresh_rank = {"fresher_match": 0, "undisclosed": 1, "experienced_only": 2}

    def _key(job: dict[str, Any]) -> tuple:
        b = job.get("breakdown") or {}
        elig = job.get("match_eligibility") or b.get("eligibility") or "review_needed"
        rec = b.get("recency_bucket") or "unknown"
        score = int(job.get("match_score") or b.get("score") or 0)
        sim = float(b.get("similarity_score") or 0.0)
        ffit = fresh_rank.get(str(b.get("fresher_fit") or "undisclosed"), 1)
        cov = float(job.get("known_evidence_coverage") or b.get("known_evidence_coverage") or 0.0)
        if sort_by == "similarity":
            return (
                0 if job.get("active", True) else 1,
                1 if elig == "ineligible" else 0,
                ffit,
                -round(sim + (score * 0.45), 1),
                -score,
                str(job.get("title") or "").lower(),
            )
        return (
            0 if job.get("active", True) else 1,
            elig_rank.get(elig, 1),
            -(score // 5),  # comparable relevance band (5-pt buckets) prioritizes <=72h inside band
            rec_rank.get(rec, 2),
            -score,
            -cov,
            str(job.get("title") or "").lower(),
        )

    return sorted(jobs, key=_key)
