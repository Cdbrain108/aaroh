"""Agentic Playwright form crawler that fills section-specific screening & profile questions safely."""
from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from aaroh.llm_router import EMAIL_OR_PHONE_RE, TaskModelRouter
from aaroh.safety import is_public_http_url, redact_secrets, safe_public_get
from aaroh.storage import AarohLedger
from modules.staging_checks import (
    AGENTIC_DOM_DISTILLER_JS,
    _FormHtmlParser,
    cdp_is_alive,
    clean_numeric_value,
    desired_choice_for_question,
    execute_planned_action,
    experience_option,
    format_skills_csv,
    is_skills_field,
    is_tag_skill_element,
    norm_key,
    normalize_skills_answer,
    ordered_skills_list,
    resolve_radio_groups,
    select_best_option,
)

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE_PATH = ROOT / "config" / "candidate_profile.json"
SNAPSHOTS_DIR = ROOT / "db" / "live_snapshots"
ALLOW_AUTO_SUBMIT = False
SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]")


class QuestionAnswerItem(BaseModel):
    agent_id: str
    section: str = ""
    question: str = ""
    answer: str = Field(
        description=(
            "Exact form answer. For any skills, technical skills, core skills, key skills, "
            "programming languages, tech stack, tools, frameworks, or keywords field/column, "
            "MUST be clean comma-separated matched & candidate skills "
            "(e.g. 'Python, PyTorch, LangGraph, RAG, FastAPI, FAISS, Docker, MCP')."
        )
    )
    source: Literal["profile", "project_fallback", "llm_router"] = "profile"
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class AgenticQuestionAnswerBatch(BaseModel):
    answers: list[QuestionAnswerItem] = Field(default_factory=list)


def _safe_snap_id(job_id: str) -> str:
    cleaned = SAFE_ID_RE.sub("_", str(job_id or "session"))[:80].strip("._")
    return cleaned or "session"


def _effective_ctx(ctx: dict[str, Any]) -> dict[str, Any]:
    """Normalize ctx so candidate overrides (from /api/agentic-apply/crawl) sync into skills/resume_text."""
    merged = dict(ctx)
    cand = dict(merged.get("candidate") or {})
    skills = list(cand.get("skills") or merged.get("skills") or [])
    resume_text = str(cand.get("summary") or merged.get("resume_text") or "")[:4000]
    job = dict(merged.get("job") or {})
    matched = list(job.get("matched_skills") or [])
    ordered = ordered_skills_list(matched, skills, resume_text=resume_text, limit=15)
    merged["skills"] = ordered or skills
    merged["resume_text"] = resume_text
    merged["skills_csv"] = format_skills_csv(matched, skills, resume_text=resume_text, limit=12)
    merged["candidate"] = {
        "summary": resume_text,
        "skills": merged["skills"],
        "roles": list(cand.get("roles") or merged.get("roles") or []),
    }
    return merged


def build_agentic_candidate_context(ledger: AarohLedger, job: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble candidate profile, Resume.pdf path, portfolio projects, and target job context."""
    raw: dict[str, Any] = {}
    if CANDIDATE_PATH.is_file():
        try:
            raw = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    saved = ledger.get_profile()
    prof = (saved or {}).get("profile") or {}
    resume_path = str((raw.get("documents") or {}).get("resume_path") or "config/Resume.pdf")
    abs_resume = (ROOT / resume_path).resolve() if not Path(resume_path).is_absolute() else Path(resume_path).resolve()
    if not abs_resume.is_file():
        fallback_pdf = ROOT / "config" / "Resume.pdf"
        abs_resume = fallback_pdf if fallback_pdf.is_file() else abs_resume

    bd = (job or {}).get("breakdown") or {}
    skills = list(prof.get("skills") or raw.get("core_skills") or [])
    roles = list(prof.get("roles") or (raw.get("career_preferences") or {}).get("target_roles") or [])
    resume_text = str(prof.get("resume_text") or "")[:4000]
    return _effective_ctx({
        "personal_info": raw.get("personal_info") or {},
        "career_preferences": raw.get("career_preferences") or {},
        "education": raw.get("education") or {},
        "experience": raw.get("experience") or [],
        "certifications": raw.get("certifications") or [],
        "portfolio_projects": prof.get("portfolio_projects") or raw.get("portfolio_projects") or [],
        "custom_answers": raw.get("custom_answers") or {},
        "application_answers": raw.get("application_answers") or {},
        "skills": skills,
        "roles": roles,
        "resume_text": resume_text,
        "resume_path": str(abs_resume) if abs_resume.is_file() else "",
        "cloud_opt_in": bool(prof.get("cloud_resume_explanation_opt_in", False)),
        "candidate": {"summary": resume_text, "skills": skills, "roles": roles},
        "job": {
            "job_id": (job or {}).get("job_id") or "",
            "title": (job or {}).get("title") or "AI Engineer",
            "company": (job or {}).get("company") or "the team",
            "description": str((job or {}).get("description") or "")[:2500],
            "matched_skills": list(bd.get("matched_skills") or []),
            "matching_projects": bd.get("matching_projects") or [],
            "tailored_pitch": bd.get("tailored_pitch") or (job or {}).get("tailored_pitch") or "",
        },
    })


def _build_project_answer(ctx: dict[str, Any], question_hint: str) -> str:
    projects = ctx.get("portfolio_projects") or []
    job = ctx.get("job") or {}
    q_low = question_hint.lower()
    chosen = projects[0] if projects else None
    for proj in projects:
        stack = f"{proj.get('name', '')} {proj.get('tech_stack', '')} {proj.get('impact_summary', '')}".lower()
        if any(tok in q_low and tok in stack for tok in ("langgraph", "rag", "qdrant", "faiss", "lora", "crewai", "fastapi", "data", "equity")):
            chosen = proj
            break
    if not chosen:
        return job.get("tailored_pitch") or ctx.get("custom_answers", {}).get("why_join", "")
    return f"{chosen.get('name')} ({chosen.get('tech_stack')}): {chosen.get('impact_summary')}"


def _field_own_hint(el: dict[str, Any]) -> str:
    label = re.sub(r"[^\x00-\x7F]+", " ", str(el.get("label") or "")).strip()
    return (
        f"{label} {el.get('name', '')} {el.get('id', '')} "
        f"{el.get('placeholder', '')} {el.get('autocomplete', '')} {el.get('data_qa', '')} {el.get('question_text', '')}"
    ).lower()


def _field_hint(el: dict[str, Any]) -> str:
    return f"{el.get('section', '')} {_field_own_hint(el)}".lower()


def _match_deterministic_field(el: dict[str, Any], ctx: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return (action_type, value, source) when field matches known profile or section facts."""
    tag, el_type = el.get("tag", ""), el.get("type", "")
    label = re.sub(r"[^\x00-\x7F]+", " ", str(el.get("label") or "")).strip()
    q_text = str(el.get("question_text") or "").strip()
    hint = _field_hint(el)

    if el_type == "file" or (tag == "input" and any(k in hint for k in ("resume", "curriculum", "upload cv", "cv"))):
        return ("upload_resume", ctx["resume_path"], "profile") if ctx.get("resume_path") else None

    if tag not in {"input", "textarea", "select"} or el_type in {"hidden", "submit", "button", "reset", "password", "search"}:
        return None
    if el.get("value") and el_type not in {"checkbox", "radio"}:
        return None

    saved_ans = {norm_key(k): str(v) for k, v in (ctx.get("application_answers") or {}).items() if str(v or "").strip()}
    for probe in (norm_key(label), norm_key(q_text)):
        if probe and probe in saved_ans:
            return ("select" if tag == "select" else "fill", saved_ans[probe], "profile")

    p, prefs, custom, edu, job = ctx["personal_info"], ctx["career_preferences"], ctx["custom_answers"], ctx["education"], ctx["job"]
    full_name = str(p.get("full_name") or "").strip()
    first_name = full_name.split()[0] if full_name else ""
    last_name = full_name.split()[-1] if " " in full_name else ""
    skills_csv = str(ctx.get("skills_csv") or format_skills_csv(job.get("matched_skills"), ctx.get("skills"), ctx.get("resume_text", "")))

    if tag == "select":
        opts = el.get("options") or []
        if any(k in hint for k in ("experience", "years", "yoe")):
            val = experience_option(opts, prefs.get("years_of_experience")) or select_best_option(
                opts, ["0-1", "0 - 1", "fresher", "entry", "less than 1", "< 1", "1"]
            )
            return ("select", val, "profile") if val else None
        select_rules: list[tuple[tuple[str, ...], list[str]]] = [
            (("authorized", "legally", "right to work", "work in india", "eligible to work"), [str(custom.get("authorized_to_work_in_india") or "Yes"), "Yes"]),
            (("sponsor", "visa"), [str(custom.get("require_sponsorship") or "No"), "No"]),
            (("relocat", "on-site", "onsite", "hybrid", "travel"), ["Yes", "Open", "Flexible"]),
            (("notice", "availability", "join", "start"), [str(custom.get("notice_period") or ""), "Immediate", "0", "15 days"]),
            (("degree", "education", "qualification"), ["B.Tech", "Bachelor", "Undergraduate", "Graduate"]),
            (("gender", "sex"), [str(custom.get("gender") or p.get("gender") or "")]),
            (("hear about", "referral", "source"), ["Company Careers", "Careers Page", "Job Board", "LinkedIn", "Other"]),
        ]
        for keys, candidates in select_rules:
            if any(k in hint for k in keys):
                val = select_best_option(opts, candidates)
                return ("select", val, "profile") if val else None
        return None

    if el_type not in {"text", "email", "tel", "url", "number"} and tag != "textarea":
        return None

    if el_type != "number" and is_skills_field(_field_own_hint(el)) and skills_csv:
        return ("fill_tags" if is_tag_skill_element(el) else "fill", skills_csv, "profile")

    is_num = el_type == "number"
    cgpa_raw = str(edu.get("cgpa") or "8.87")
    exp_ctc_raw = str(prefs.get("expected_ctc_lpa") or "8-14 LPA")
    cur_ctc_raw = str(prefs.get("current_ctc_lpa") or "0")
    yoe_raw = str(prefs.get("years_of_experience") or "0.5")
    notice_raw = str(custom.get("notice_period") or "Immediate Joiner (0 days)")
    grad_raw = str(edu.get("year") or "2024")

    text_rules: list[tuple[tuple[str, ...], str]] = [
        (("first name", "given name", "first_name", "firstname", "given-name"), first_name),
        (("last name", "family name", "surname", "last_name", "lastname", "family-name"), last_name),
        (("full name", "your name", "candidate_name", "fullname", "applicant_name"), full_name),
        (("email", "e-mail", "email_address"), str(p.get("email") or "")),
        (("phone", "mobile", "telephone", "phone_number"), str(p.get("phone") or "")),
        (("linkedin", "urls[linkedin]"), str(p.get("linkedin") or "")),
        (("github", "urls[github]"), str(p.get("github") or "")),
        (("portfolio", "website", "urls[portfolio]", "urls[website]"), str(p.get("portfolio") or "")),
        (("current company", "current organization", "current employer"), str(custom.get("current_organization") or "Not currently employed (2024 AI Graduate)")),
        (("college", "university", "institution", "school"), str(edu.get("institution") or "")),
        (("degree", "major", "specialization", "qualification"), str(edu.get("degree") or "")),
        (("graduation year", "passing year", "year of passing"), clean_numeric_value(grad_raw) if is_num else grad_raw),
        (("cgpa", "gpa", "grade", "percentage"), clean_numeric_value(cgpa_raw) if is_num else cgpa_raw),
        (("notice period", "how soon can you join", "earliest start", "availability"), "0" if is_num else notice_raw),
        (("expected ctc", "expected salary", "desired compensation", "salary expectation", "expected compensation"), clean_numeric_value(exp_ctc_raw) if is_num else exp_ctc_raw),
        (("current ctc", "current salary", "current compensation"), clean_numeric_value(cur_ctc_raw) if is_num else cur_ctc_raw),
        (("years of experience", "total experience", "how many years"), clean_numeric_value(yoe_raw) if is_num else yoe_raw),
        (("relocat", "willing to relocate"), "Yes, open to relocation across Bengaluru, Hyderabad, Pune, or remote/hybrid."),
        (("country",), "India"),
        (("city", "current location", "address", "location"), str(p.get("location") or "Hyderabad, Telangana")),
        (("certification", "certificate"), ", ".join(ctx.get("certifications") or [])),
    ]
    if str(el.get("name") or "").strip().lower() == "name" and full_name:
        return ("fill", full_name, "profile")
    for keys, val in text_rules:
        if val and any(k in hint for k in keys):
            return ("fill", val, "profile")
    if any(k in hint for k in ("why join", "why do you want", "why are you interested", "why this company", "cover letter", "motivation", "why should we hire")):
        pitch = job.get("tailored_pitch") or custom.get("why_join") or ""
        if pitch:
            return ("fill", f"{pitch} Excited to contribute to {job.get('title')} at {job.get('company')}.", "project_fallback")
    if any(k in hint for k in ("project", "built", "agentic", "rag", "langgraph", "llm", "describe your experience", "tell us about yourself", "summary")):
        return ("fill", _build_project_answer(ctx, hint), "project_fallback")
    return None


def _local_answer_question(el: dict[str, Any], ctx: dict[str, Any]) -> QuestionAnswerItem | None:
    """Deterministic grounded fallback for custom section/question prompts when offline or unkeyed."""
    section = str(el.get("section") or "General")
    q_label = re.sub(r"\s+", " ", str(el.get("question_text") or el.get("label") or el.get("name") or "")).strip()[:220]
    hint = f"{section} {q_label} {el.get('name', '')} {el.get('id', '')}".lower()
    skills_csv = str(ctx.get("skills_csv") or format_skills_csv((ctx.get("job") or {}).get("matched_skills"), ctx.get("skills"), ctx.get("resume_text", "")))

    if el.get("tag") in {"select", "radio_group"}:
        opts = el.get("options") or []
        desired = desired_choice_for_question(hint, ctx)
        val = select_best_option(opts, ([desired] if desired else []) + ["Yes", "Immediate", "0-1", "1", "India", "Other"])
        if not val and len(opts) == 1:
            val = str(opts[0].get("value") or opts[0].get("text") or "")
        return QuestionAnswerItem(agent_id=el["agent_id"], section=section, question=q_label, answer=val, source="project_fallback", confidence=0.7) if val else None

    if is_skills_field(_field_own_hint(el)) and el.get("type") != "number" and skills_csv:
        return QuestionAnswerItem(agent_id=el["agent_id"], section=section, question=q_label, answer=skills_csv, source="profile", confidence=0.92)

    if el.get("tag") == "textarea" or el.get("type") in {"text", "url"}:
        job, edu, exps = ctx["job"], ctx["education"], ctx.get("experience") or []
        exp_line = f"{exps[0].get('role')} at {exps[0].get('company')} ({exps[0].get('duration')})" if exps else "2024 B.Tech AI graduate"
        if any(k in hint for k in ("intern", "work history", "previous", "background", "about")):
            ans = f"{edu.get('degree', 'B.Tech AI')} ({edu.get('year', '2024')}, CGPA {edu.get('cgpa', '8.87')}). Experience: {exp_line}. Core project: {_build_project_answer(ctx, hint)}"
        elif any(k in hint for k in ("yes", "no", "comfortable", "willing", "confirm", "relocate", "hybrid", "onsite", "remote")):
            ans = "Yes"
        else:
            skills_txt = ", ".join((job.get("matched_skills") or ctx.get("skills") or [])[:6])
            ans = f"Relevant to {job.get('title')} at {job.get('company')}: hands-on with {skills_txt}. {_build_project_answer(ctx, hint)}"
        return QuestionAnswerItem(agent_id=el["agent_id"], section=section, question=q_label, answer=ans[:480], source="project_fallback", confidence=0.72)
    return None


async def solve_unseen_questions_agentic(
    unseen: list[dict[str, Any]],
    ctx: dict[str, Any],
    ledger: AarohLedger,
) -> dict[str, QuestionAnswerItem]:
    """Use TaskModelRouter (with deterministic project/profile fallback) to answer custom form sections."""
    if not unseen:
        return {}
    ctx = _effective_ctx(ctx)
    skills_csv = str(ctx.get("skills_csv") or "")

    def fallback_batch() -> AgenticQuestionAnswerBatch:
        return AgenticQuestionAnswerBatch(answers=[ans for el in unseen if (ans := _local_answer_question(el, ctx)) is not None])

    sanitized_profile = EMAIL_OR_PHONE_RE.sub("[redacted]", json.dumps({
        "degree": ctx.get("education"),
        "experience": ctx.get("experience"),
        "certifications": ctx.get("certifications"),
        "skills": (ctx.get("skills") or [])[:15],
        "skills_csv": skills_csv,
        "projects": ctx.get("portfolio_projects"),
        "preferences": {k: v for k, v in (ctx.get("career_preferences") or {}).items() if k in {"experience_level", "years_of_experience", "notice_period_days", "expected_ctc_lpa", "preferred_locations"}},
    }, ensure_ascii=False))
    questions_payload = [
        {
            "agent_id": el["agent_id"],
            "section": el.get("section") or "",
            "question": str(el.get("question_text") or el.get("label") or "")[:200],
            "field_type": el.get("tag") if el.get("tag") in {"select", "radio_group"} else el.get("type"),
            "required": bool(el.get("is_required")),
            "options": [o.get("text") for o in (el.get("options") or [])[:12]],
        }
        for el in unseen[:15]
    ]
    router = TaskModelRouter(ledger)
    try:
        res = await router.route_task(
            task="agentic_form_question_answering",
            data_class="public_job_evidence",
            payload={
                "instructions": (
                    "Answer every question accurately using only candidate_summary and target_job. "
                    "CRITICAL SKILLS RULE: For any field or column asking for skills, technical skills, "
                    "core skills, key skills, programming languages, tech stack, tools, frameworks, or keywords, "
                    "output ONLY clean comma-separated matched & candidate skills "
                    "(e.g. 'Python, PyTorch, LangGraph, RAG, FastAPI, FAISS, Docker, MCP') with no bullets or extra sentences. "
                    "For dropdowns or radio_group fields, return the exact matching option text from options. "
                    "For experience questions, prefer fresher / 0-1 years. Never fabricate credentials."
                ),
                "preferred_skills_csv": skills_csv,
                "target_job": {"title": ctx["job"]["title"], "company": ctx["job"]["company"], "matched_skills": (ctx["job"].get("matched_skills") or [])[:12]},
                "candidate_summary": sanitized_profile,
                "questions": questions_payload,
            },
            schema_cls=AgenticQuestionAnswerBatch,
            fallback_fn=fallback_batch,
            cloud_resume_explanation_opt_in=bool(ctx.get("cloud_opt_in")),
        )
        route_alias = res.get("route_alias", "project_fallback")
        batch: AgenticQuestionAnswerBatch = res["output"]
        source: Literal["profile", "project_fallback", "llm_router"] = "project_fallback" if route_alias == "local_evidence_templates" else "llm_router"
    except Exception:
        batch = fallback_batch()
        source = "project_fallback"

    by_id = {el["agent_id"]: el for el in unseen}
    mapped: dict[str, QuestionAnswerItem] = {}
    for item in batch.answers:
        cleaned = redact_secrets(item.answer).strip()
        el = by_id.get(item.agent_id, {})
        if cleaned and el.get("type") != "number" and is_skills_field(_field_own_hint(el)):
            cleaned = normalize_skills_answer(cleaned, skills_csv)
        if cleaned:
            mapped[item.agent_id] = QuestionAnswerItem(
                agent_id=item.agent_id, section=item.section, question=item.question,
                answer=cleaned[:600], source=source if source == "llm_router" else item.source, confidence=item.confidence,
            )
    for el in unseen:
        if el["agent_id"] not in mapped:
            fb = _local_answer_question(el, ctx)
            if fb and fb.answer.strip():
                mapped[el["agent_id"]] = fb
    return mapped


async def plan_agentic_step(
    distilled: list[dict[str, Any]],
    ctx: dict[str, Any],
    ledger: AarohLedger,
) -> dict[str, Any]:
    """Plan deterministic + agentic Q&A actions for one crawled page step (never submits)."""
    ctx = _effective_ctx(ctx)
    actions: list[dict[str, Any]] = []
    unseen: list[dict[str, Any]] = []
    answered_trace: list[dict[str, Any]] = []
    submit_id: str | None = None
    next_id: str | None = None
    radios: list[dict[str, Any]] = []

    has_inputs = any(el.get("tag") in {"input", "textarea", "select"} and el.get("type") not in {"button", "submit"} for el in distilled)
    for el in distilled:
        aid, tag, el_type = el["agent_id"], el.get("tag", ""), el.get("type", "")
        btn_txt = str(el.get("label") or "").strip().lower()
        if tag in {"button", "a"} or el_type in {"button", "submit"}:
            if not has_inputs and tag == "a" and (any(k in btn_txt for k in ("apply", "start application")) or "apply" in str(el.get("href") or "").lower()):
                return {"page_status": "in_progress", "actions": [{"agent_id": aid, "action_type": "click", "value": "Apply", "label": el.get("label") or "Apply", "frame_idx": el.get("frame_idx")}], "answered": [], "submit_present": False}
            if el_type == "submit" or any(k in btn_txt for k in ("submit application", "send application", "complete application", "submit")):
                if not re.fullmatch(r"next|continue|review|save & continue", btn_txt):
                    submit_id = aid
                    continue
            if any(k in btn_txt for k in ("next", "continue", "review", "save & continue", "proceed")):
                next_id = aid
            continue
        if el_type == "radio":
            radios.append(el)
            continue

        matched = _match_deterministic_field(el, ctx)
        if matched is not None:
            act_type, val, src = matched
            actions.append({"agent_id": aid, "action_type": act_type, "value": val, "label": el.get("label") or el.get("section") or aid, "section": el.get("section") or "", "frame_idx": el.get("frame_idx"), "is_tag_input": act_type == "fill_tags" or is_tag_skill_element(el)})
            answered_trace.append({"section": el.get("section") or "Profile", "question": el.get("label") or el.get("question_text") or aid, "answer": Path(val).name if act_type == "upload_resume" else val[:160], "source": src})
        elif el.get("tag") in {"textarea", "select"} or el.get("type") in {"text", "url", "number"}:
            if not el.get("value"):
                unseen.append(el)

    r_actions, r_answered, r_unseen, r_lookup = resolve_radio_groups(radios, ctx)
    actions.extend(r_actions)
    answered_trace.extend(r_answered)
    unseen.extend(r_unseen)

    solved = await solve_unseen_questions_agentic(unseen, ctx, ledger)
    for el in unseen:
        item = solved.get(el["agent_id"])
        if not item:
            continue
        if el.get("tag") == "radio_group":
            target = r_lookup.get(el["agent_id"], {}).get(item.answer.strip().casefold())
            if target:
                actions.append({"agent_id": target["agent_id"], "action_type": "radio", "value": item.answer, "label": item.question or el.get("label"), "section": el.get("section") or "", "frame_idx": target.get("frame_idx")})
                answered_trace.append({"section": item.section or "Screening", "question": item.question or el.get("label") or el["agent_id"], "answer": item.answer[:160], "source": item.source})
            continue
        is_tag = el.get("type") != "number" and is_skills_field(_field_own_hint(el)) and is_tag_skill_element(el)
        act_type = "select" if el.get("tag") == "select" else ("fill_tags" if is_tag else "fill")
        actions.append({"agent_id": el["agent_id"], "action_type": act_type, "value": item.answer, "label": el.get("label") or item.question, "section": el.get("section") or "", "frame_idx": el.get("frame_idx"), "is_tag_input": is_tag})
        answered_trace.append({"section": item.section or "Screening", "question": item.question or el.get("label") or el["agent_id"], "answer": item.answer[:160], "source": item.source})

    if next_id and not submit_id and actions:
        actions.append({"agent_id": next_id, "action_type": "click", "value": "Next", "label": "Next Step", "section": "", "frame_idx": None})
        status = "in_progress"
    else:
        status = "needs_human_review"
    return {"page_status": status, "actions": actions, "answered": answered_trace, "submit_present": bool(submit_id)}


async def _fetch_ats_questions(url: str) -> list[dict[str, Any]]:
    """Fetch structured Greenhouse custom questions when available via public JSON API."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    seg = [p for p in parts.path.split("/") if p]
    if "greenhouse.io" in host and len(seg) >= 3 and seg[1] == "jobs":
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{seg[0]}/jobs/{seg[2]}?questions=true"
        try:
            resp = await safe_public_get(api_url, timeout=12.0)
            out: list[dict[str, Any]] = []
            for idx, q in enumerate(resp.json().get("questions") or [], 1):
                f0 = (q.get("fields") or [{}])[0] or {}
                opts = [{"value": str(v.get("value") or v.get("label") or ""), "text": str(v.get("label") or "")} for v in (f0.get("values") or [])]
                ftype = str(f0.get("type") or "input_text")
                out.append({
                    "agent_id": f"gh-{idx}", "tag": "select" if opts else ("textarea" if "long" in ftype else "input"),
                    "type": "file" if "file" in ftype else ("select" if opts else "text"), "label": str(q.get("label") or ""),
                    "question_text": str(q.get("label") or ""), "section": "Employer Application", "name": str(f0.get("name") or ""),
                    "id": "", "placeholder": "", "autocomplete": "", "data_qa": "", "href": "", "value": "", "checked": False,
                    "is_required": bool(q.get("required")), "options": opts,
                })
            return out
        except Exception:
            return []
    return []


async def _http_crawl_and_answer_form(url: str, ctx: dict[str, Any], ledger: AarohLedger, *, job_id: str) -> dict[str, Any]:
    """Server-safe fallback crawler that extracts HTML/ATS form questions & solves them with AI."""
    distilled = await _fetch_ats_questions(url)
    if not distilled:
        parts = urlsplit(url)
        target_url = url.rstrip("/") + "/apply" if (parts.hostname or "").lower() == "jobs.lever.co" and not parts.path.rstrip("/").endswith("/apply") else url
        try:
            resp = await safe_public_get(target_url, timeout=14.0)
            parser = _FormHtmlParser()
            parser.feed(resp.text[:400_000])
            distilled = parser.elements
        except Exception:
            distilled = []
    if not distilled:
        distilled = [
            {"agent_id": "prep-0", "tag": "input", "type": "text", "label": "Technical Skills", "question_text": "Technical Skills / Tech Stack", "section": "Skills & Stack", "name": "skills", "id": "", "placeholder": "", "autocomplete": "", "data_qa": "", "href": "", "value": "", "checked": False, "is_required": True, "options": []},
            {"agent_id": "prep-1", "tag": "textarea", "type": "textarea", "label": "Why do you want to join?", "question_text": f"Why are you interested in {ctx['job'].get('title')} at {ctx['job'].get('company')}?", "section": "Screening Questions", "name": "why_join", "id": "", "placeholder": "", "autocomplete": "", "data_qa": "", "href": "", "value": "", "checked": False, "is_required": True, "options": []},
            {"agent_id": "prep-2", "tag": "textarea", "type": "textarea", "label": "Relevant AI Project", "question_text": "Describe your most relevant LangGraph, RAG, or LLM project.", "section": "Technical Background", "name": "project", "id": "", "placeholder": "", "autocomplete": "", "data_qa": "", "href": "", "value": "", "checked": False, "is_required": True, "options": []},
            {"agent_id": "prep-3", "tag": "input", "type": "text", "label": "Notice Period", "question_text": "Notice period / availability", "section": "Logistics", "name": "notice", "id": "", "placeholder": "", "autocomplete": "", "data_qa": "", "href": "", "value": "", "checked": False, "is_required": True, "options": []},
        ]
    plan = await plan_agentic_step(distilled, ctx, ledger)
    return {
        "status": "crawled_qa_ready", "job_id": job_id, "url": url, "steps_completed": 1,
        "filled_count": len(plan["answered"]), "answered_questions": plan["answered"], "screenshot_url": "",
        "message": "Crawled form sections and prepared profile + AI answers (headless fallback; ALLOW_AUTO_SUBMIT=false).",
        "allow_auto_submit": False,
    }


async def setup_chrome_with_cdp() -> dict[str, Any]:
    """Ensure a visible personal Chrome instance is running with CDP port 9222 enabled."""
    import shutil
    import subprocess

    cdp_url = os.getenv("AUTOAPPLY_CDP_URL", "http://127.0.0.1:9222").strip()
    if cdp_is_alive(cdp_url):
        return {"status": "already_running", "cdp_url": cdp_url, "message": "Chrome CDP session is already active on port 9222."}

    chrome_dir = Path(os.getenv("CHROME_USER_DATA_DIR", str(ROOT / "chrome_profile"))).resolve()
    chrome_dir.mkdir(parents=True, exist_ok=True)
    candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"),
    ]
    exe = next((p for p in candidates if p and Path(p).is_file()), None)
    if exe:
        subprocess.Popen(
            [exe, "--remote-debugging-port=9222", f"--user-data-dir={chrome_dir}", "--no-first-run", "--no-default-browser-check", "https://www.linkedin.com/login", "https://www.naukri.com/nlogin/login"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(10):
            await asyncio.sleep(0.3)
            if cdp_is_alive(cdp_url):
                break
        return {"status": "browser_opened", "cdp_url": cdp_url, "message": "Launched Chrome with CDP port 9222. Sign in to portals; Agentic Auto-Apply will reuse tabs cleanly."}
    from modules.live_dom_applier import open_login_setup_browser
    return await open_login_setup_browser()


async def _connect_browser_or_context(pw: Any, cdp_url: str, chrome_dir: Path, *, headless: bool) -> tuple[Any, Any]:
    """Connect to existing CDP Chrome cleanly, falling back safely without profile-lock crashes."""
    endpoints = [cdp_url]
    with suppress(Exception):
        from modules.personal_chrome import personal_endpoint
        ep = personal_endpoint()
        if ep and ep not in endpoints:
            endpoints.append(ep)

    for ep in endpoints:
        if ep.startswith("http") and not cdp_is_alive(ep):
            continue
        try:
            browser = await pw.chromium.connect_over_cdp(ep, timeout=2500)
            return (browser.contexts[0] if browser.contexts else await browser.new_context()), None
        except Exception:
            continue

    if not headless:
        with suppress(Exception):
            context = await pw.chromium.launch_persistent_context(user_data_dir=str(chrome_dir), headless=False, args=["--start-maximized"])
            return context, context

    browser = await pw.chromium.launch(headless=headless)
    return await browser.new_context(), browser


async def run_agentic_application(
    ledger: AarohLedger,
    *,
    job_id: str,
    url: str,
    title: str = "",
    company: str = "",
    headless: bool = False,
    allow_test_file: bool = False,
    override_ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Crawl & fill an employer application page step-by-step in Chrome (or HTTP fallback); never submits."""
    if ALLOW_AUTO_SUBMIT:
        raise RuntimeError("ALLOW_AUTO_SUBMIT must remain False.")
    if not allow_test_file and not is_public_http_url(url):
        raise ValueError("Target application URL must be a valid public HTTP(S) URL.")

    job = ledger.get_job_detail(job_id) or {"job_id": job_id, "title": title or "AI Engineer", "company": company or "Employer", "description": ""}
    ctx = _effective_ctx(dict(override_ctx) if override_ctx else build_agentic_candidate_context(ledger, job))
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    snap_id = _safe_snap_id(job_id)
    snap_path = SNAPSHOTS_DIR / f"{snap_id}.png"

    try:
        from playwright.async_api import async_playwright
        from modules.live_dom_applier import detect_security_or_login_gate
    except ImportError:
        return await _http_crawl_and_answer_form(url, ctx, ledger, job_id=job_id)

    cdp_url = os.getenv("AUTOAPPLY_CDP_URL", "http://127.0.0.1:9222").strip()
    chrome_dir = Path(os.getenv("CHROME_USER_DATA_DIR", str(ROOT / "chrome_profile"))).resolve()
    chrome_dir.mkdir(parents=True, exist_ok=True)
    all_answered: list[dict[str, Any]] = []
    seen_qa: set[tuple[str, str]] = set()
    steps_completed = 0

    try:
        async with async_playwright() as pw:
            context, close_target = await _connect_browser_or_context(pw, cdp_url, chrome_dir, headless=headless)
            page = await context.new_page()
            try:
                await page.goto(url, timeout=35000, wait_until="domcontentloaded")
                await page.wait_for_timeout(1200)
                for step in range(1, 7):
                    steps_completed = step
                    gate = await detect_security_or_login_gate(page)
                    if gate:
                        await page.screenshot(path=str(snap_path), full_page=False)
                        return {
                            "status": "needs_login_or_verification", "job_id": job_id, "url": page.url,
                            "steps_completed": steps_completed, "answered_questions": all_answered,
                            "screenshot_url": f"/api/agentic-apply/screenshot/{snap_id}",
                            "message": gate.get("reason") or "Complete login or CAPTCHA verification in Chrome.", "allow_auto_submit": False,
                        }
                    frames: dict[int | None, Any] = {None: page.main_frame}
                    distilled = list(await page.evaluate(AGENTIC_DOM_DISTILLER_JS, "m-"))
                    for item in distilled:
                        item["frame_idx"] = None
                    for f_idx, frame in enumerate(page.frames):
                        if frame == page.main_frame:
                            continue
                        frames[f_idx] = frame
                        with suppress(Exception):
                            f_items = await frame.evaluate(AGENTIC_DOM_DISTILLER_JS, f"f{f_idx}-")
                            for item in f_items:
                                item["frame_idx"] = f_idx
                            distilled.extend(f_items)

                    plan = await plan_agentic_step(distilled, ctx, ledger)
                    verified_indices: set[int] = set()
                    for idx, act in enumerate(plan["actions"]):
                        frame = frames.get(act.get("frame_idx"))
                        if not frame or frame.is_detached():
                            continue
                        loc = frame.locator(f'[data-agent-id="{act["agent_id"]}"]')
                        if await loc.count() == 1:
                            if await execute_planned_action(loc, act, allow_test_file=allow_test_file):
                                verified_indices.add(idx)

                    for idx, ans in enumerate(plan["answered"]):
                        if idx not in verified_indices:
                            continue
                        key = (str(ans.get("section") or ""), str(ans.get("question") or ""))
                        if key not in seen_qa:
                            seen_qa.add(key)
                            all_answered.append(ans)
                    await page.screenshot(path=str(snap_path), full_page=False)
                    if plan["page_status"] != "in_progress":
                        break
                    await asyncio.sleep(0.8)

                if not all_answered and not allow_test_file:
                    http_res = await _http_crawl_and_answer_form(url, ctx, ledger, job_id=job_id)
                    if http_res.get("filled_count", 0) > 0:
                        return http_res

                with suppress(Exception):
                    ledger.record_telemetry(
                        run_id="agentic-apply",
                        category="agentic_apply",
                        provider="playwright",
                        tool_or_route="agentic_crawler",
                        status_class="staged_for_review",
                        usage={"steps": steps_completed, "answered_count": len(all_answered)},
                        trace_id=job_id,
                    )
                return {
                    "status": "staged_for_review", "job_id": job_id, "url": page.url,
                    "steps_completed": steps_completed, "filled_count": len(all_answered),
                    "answered_questions": all_answered, "screenshot_url": f"/api/agentic-apply/screenshot/{snap_id}",
                    "message": "Agentic form crawler filled profile & section questions. Paused before final Submit (ALLOW_AUTO_SUBMIT=false).",
                    "allow_auto_submit": False,
                }
            finally:
                if close_target is not None:
                    with suppress(Exception):
                        await close_target.close()
    except Exception:
        return await _http_crawl_and_answer_form(url, ctx, ledger, job_id=job_id)
