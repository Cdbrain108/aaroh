"""FastAPI router exposing Auto-Run scheduler, active legacy workflows, and Agentic Playwright applier."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from aaroh.agentic_applier import (
    SNAPSHOTS_DIR,
    _safe_snap_id,
    build_agentic_candidate_context,
    run_agentic_application,
    setup_chrome_with_cdp,
)
from aaroh.autorun import AutoRunSupervisor
from aaroh.legacy_actions import (
    create_hr_outreach_draft,
    export_firebase_aaroh_snapshot,
    get_combined_dom_logs,
    get_hiring_news,
    run_legacy_links_verification,
    run_linkedin_quick_search,
    send_hr_outreach_draft,
)
from aaroh.legacy_bridge import (
    get_fast_legacy_feed_preview,
    get_legacy_overview,
    get_legacy_walkins,
    invalidate_legacy_caches,
)
from aaroh.mail_mcp import is_valid_email
from aaroh.matching import sort_ranked_jobs
from aaroh.resume import extract_resume_text, extract_skills_from_resume
from aaroh.resume_matcher import match_uploaded_resume
from aaroh.safety import stable_hash
from aaroh.storage import AarohLedger

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testclient"}


class AutoRunToggleReq(BaseModel):
    enabled: bool


class AutoRunConfigReq(BaseModel):
    interval_minutes: int | None = Field(default=None, ge=15, le=720)
    walkin_interval_minutes: int | None = Field(default=None, ge=60, le=1440)
    cities: list[str] | None = None
    include_legacy_scouts: bool | None = None


class MailDigestConfigReq(BaseModel):
    recipient_email: str | None = Field(default=None, max_length=180)
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=15, le=1440)
    fresher_only: bool | None = None
    max_jobs: int | None = Field(default=None, ge=3, le=25)
    resume_text: str | None = Field(default=None, max_length=100_000)
    skills: list[str] | None = None
    resume_filename: str | None = Field(default=None, max_length=160)


class LinkedInSearchReq(BaseModel):
    role: str = Field(default="Associate Generative AI Engineer", min_length=2, max_length=120)
    location: str = Field(default="Bengaluru, India", min_length=2, max_length=120)


class HrDraftReq(BaseModel):
    job_id: str = Field(default="", max_length=160)
    company: str = Field(min_length=1, max_length=160)
    role: str = Field(min_length=1, max_length=160)
    recipient_email: str = Field(min_length=5, max_length=180)
    recruiter_name: str = Field(default="Hiring Team", max_length=120)


class HrSendReq(BaseModel):
    body: str | None = Field(default=None, max_length=8000)


class AgenticApplyReq(BaseModel):
    job_id: str = Field(default="", max_length=160)
    url: str = Field(min_length=8, max_length=2048)
    title: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=160)
    headless: bool = False
    resume_summary: str = Field(default="", max_length=6000)
    skills: list[str] = Field(default_factory=list)


async def _extract_mail_digest_payload(request: Request) -> dict[str, Any]:
    """Parse JSON or multipart/form-data payload (including attached résumé file) for Mail Digest routes."""
    ctype = (request.headers.get("content-type") or "").lower()
    out: dict[str, Any] = {}
    if "multipart/form-data" in ctype:
        form = await request.form()
        for key in ("recipient_email", "resume_text", "resume_filename"):
            if form.get(key) is not None:
                out[key] = str(form.get(key) or "")
        for bkey in ("enabled", "fresher_only", "preview_only"):
            if form.get(bkey) is not None:
                out[bkey] = str(form.get(bkey)).lower() in {"1", "true", "yes"}
        for ikey in ("interval_minutes", "max_jobs"):
            if form.get(ikey) is not None:
                try:
                    out[ikey] = int(str(form.get(ikey)))
                except ValueError:
                    out[ikey] = None
        if form.get("skills"):
            out["skills"] = [s.strip() for s in str(form.get("skills")).split(",") if s.strip()]
        up_file = form.get("file")
        if up_file is not None and hasattr(up_file, "read"):
            raw = await up_file.read()
            if raw:
                if len(raw) > 5 * 1024 * 1024:
                    raise HTTPException(400, "Resume file must be under 5 MB.")
                fname = str(getattr(up_file, "filename", None) or "resume.txt").strip()
                try:
                    r_txt = extract_resume_text(fname, raw)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
                out["resume_text"] = r_txt
                out["resume_filename"] = fname
                if not out.get("skills"):
                    out["skills"] = extract_skills_from_resume(r_txt)[:25]
    else:
        raw_body = await request.body()
        body: dict[str, Any] = {}
        if raw_body:
            try:
                parsed = json.loads(raw_body)
                if isinstance(parsed, dict):
                    body = parsed
            except ValueError as exc:
                raise HTTPException(400, "Invalid JSON payload.") from exc
        out.update(body)
        if isinstance(body.get("skills"), str):
            out["skills"] = [s.strip() for s in body["skills"].split(",") if s.strip()]
        if out.get("resume_text") and not out.get("skills"):
            out["skills"] = extract_skills_from_resume(str(out["resume_text"]))[:25]
    email = out.get("recipient_email")
    if email is not None and str(email).strip() and not is_valid_email(str(email)):
        raise HTTPException(400, "Enter a valid recipient email address.")
    return out


def _require_loopback(request: Request, action: str) -> None:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    host = request.client.host if request.client else ""
    if forwarded or host not in LOOPBACK_HOSTS:
        raise HTTPException(403, f"{action} can only be triggered from localhost.")


def create_legacy_actions_router(
    ledger: AarohLedger,
    supervisor: AutoRunSupervisor,
    *,
    demo: bool,
    legacy_path: Path,
) -> APIRouter:
    router = APIRouter(tags=["Legacy & Agentic Workflows"])

    @router.get("/api/autorun/status")
    def autorun_status() -> dict[str, Any]:
        return supervisor.status()

    @router.post("/api/autorun/toggle")
    def autorun_toggle(req: AutoRunToggleReq) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Auto-run is disabled in demo mode.")
        return supervisor.set_enabled(req.enabled)

    @router.post("/api/autorun/configure")
    def autorun_configure(req: AutoRunConfigReq) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Auto-run is disabled in demo mode.")
        return supervisor.configure(
            interval_minutes=req.interval_minutes,
            walkin_interval_minutes=req.walkin_interval_minutes,
            cities=req.cities,
            include_legacy_scouts=req.include_legacy_scouts,
        )

    @router.post("/api/walkins/autorun-now")
    async def walkins_autorun_now() -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Walk-in scout is disabled in demo mode.")
        return await supervisor.run_walkins_now()

    @router.get("/api/mail-digest/config")
    def get_mail_digest_config() -> dict[str, Any]:
        return supervisor.get_mail_digest_config()

    @router.post("/api/mail-digest/config")
    async def update_mail_digest_config(request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Mail digest scheduling is disabled in demo mode.")
        payload = await _extract_mail_digest_payload(request)
        return supervisor.configure_mail_digest(
            recipient_email=payload.get("recipient_email"),
            enabled=payload.get("enabled"),
            interval_minutes=payload.get("interval_minutes"),
            fresher_only=payload.get("fresher_only"),
            max_jobs=payload.get("max_jobs"),
            resume_text=payload.get("resume_text"),
            skills=payload.get("skills"),
            resume_filename=payload.get("resume_filename"),
        )

    @router.post("/api/mail-digest/send-now")
    async def send_mail_digest_now(request: Request) -> dict[str, Any]:
        payload = await _extract_mail_digest_payload(request)
        recipient_email = payload.get("recipient_email")
        fresher_only = payload.get("fresher_only")
        max_jobs = payload.get("max_jobs")
        resume_text = payload.get("resume_text")
        skills = payload.get("skills") if isinstance(payload.get("skills"), list) else None
        preview_only = bool(payload.get("preview_only", False))
        if not demo and (payload.get("resume_filename") or (resume_text and not preview_only)):
            supervisor.configure_mail_digest(
                recipient_email=recipient_email,
                resume_text=resume_text,
                skills=skills,
                resume_filename=payload.get("resume_filename"),
            )
        if demo:
            preview_only = True
        return await supervisor.send_mail_digest_now(
            recipient_email=recipient_email,
            fresher_only=fresher_only,
            resume_text=resume_text,
            skills=skills,
            max_jobs=max_jobs,
            preview_only=preview_only,
        )

    @router.post("/api/autorun/run-now")
    async def autorun_run_now(background: BackgroundTasks, sync: bool = Query(default=False)) -> dict[str, Any]:
        if sync:
            return await supervisor.run_once()
        if supervisor.status().get("busy"):
            return {"status": "already_running", **supervisor.status()}
        background.add_task(supervisor.run_once)
        return {"status": "started", **supervisor.status()}

    @router.post("/api/legacy/search-linkedin")
    async def legacy_search_linkedin(req: LinkedInSearchReq) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        return await run_linkedin_quick_search(ledger, legacy_path, role=req.role, location=req.location)

    @router.post("/api/legacy/verify-links")
    async def legacy_verify_links() -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        return await run_legacy_links_verification(ledger, legacy_path)

    @router.get("/api/legacy/news")
    def legacy_news(limit: int = Query(default=40, ge=1, le=100)) -> dict[str, Any]:
        if demo:
            return {"updates": [], "announcements": [], "total": 0}
        return get_hiring_news(legacy_path, limit=limit)

    @router.post("/api/legacy/hr-draft")
    def legacy_hr_draft(req: HrDraftReq) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        if "@" not in req.recipient_email or "." not in req.recipient_email.split("@")[-1]:
            raise HTTPException(400, "Enter a valid recipient email address.")
        return create_hr_outreach_draft(
            job_id=req.job_id,
            company=req.company,
            role=req.role,
            recipient_email=req.recipient_email.strip(),
            recruiter_name=req.recruiter_name.strip() or "Hiring Team",
        )

    @router.post("/api/legacy/hr-send/{outreach_id}")
    def legacy_hr_send(outreach_id: int, req: HrSendReq, request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        _require_loopback(request, "HR outreach sending")
        try:
            return send_hr_outreach_draft(outreach_id, body_override=req.body)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @router.get("/api/profile/resume-pdf")
    def download_resume_pdf() -> FileResponse:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        pdf = ROOT / "config" / "Resume.pdf"
        if not pdf.is_file():
            raise HTTPException(404, "Resume.pdf not found in config/ directory.")
        return FileResponse(str(pdf), media_type="application/pdf", filename="Anuj_Kesharwani_Resume.pdf")

    @router.post("/api/agentic-apply/run")
    async def agentic_apply_run(req: AgenticApplyReq, request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Agentic Playwright crawler is disabled in demo mode.")
        _require_loopback(request, "Agentic Chrome automation")
        jid = req.job_id.strip() or f"direct-{stable_hash(req.url.strip(), 12)}"
        try:
            return await run_agentic_application(
                ledger,
                job_id=jid,
                url=req.url.strip(),
                title=req.title.strip(),
                company=req.company.strip(),
                headless=req.headless,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/api/agentic-apply/setup-chrome")
    async def agentic_setup_chrome(request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        _require_loopback(request, "Chrome setup browser")
        return await setup_chrome_with_cdp()

    @router.post("/api/agentic-apply/crawl")
    async def agentic_apply_crawl(req: AgenticApplyReq) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        jid = req.job_id.strip() or f"crawl-{stable_hash(req.url.strip(), 12)}"
        job = ledger.get_job_detail(jid) or {
            "job_id": jid,
            "title": req.title.strip() or "AI Engineer",
            "company": req.company.strip() or "Employer",
            "description": "",
        }
        override_ctx = None
        if req.resume_summary.strip() or req.skills:
            base_ctx = build_agentic_candidate_context(ledger, job)
            cand = dict(base_ctx["candidate"])
            if req.resume_summary.strip():
                cand["summary"] = req.resume_summary.strip()[:4000]
            if req.skills:
                cand["skills"] = [str(s)[:60] for s in req.skills[:25]]
            override_ctx = {**base_ctx, "candidate": cand}
        try:
            return await run_agentic_application(
                ledger,
                job_id=jid,
                url=req.url.strip(),
                title=req.title.strip(),
                company=req.company.strip(),
                headless=True,
                override_ctx=override_ctx,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/api/public/feed")
    def public_feed(limit: int = Query(default=120, ge=1, le=200)) -> dict[str, Any]:
        ar_st = supervisor.status()
        mail_st = supervisor.get_mail_digest_config(mask_email=True)
        if demo:
            return {"counts": {}, "autorun": ar_st, "mail_digest": mail_st, "v2_jobs": [], "legacy_jobs": [], "walkins": [], "hiring_news": {"updates": [], "announcements": [], "total": 0}, "companies": []}
        cache_key = f"public_feed:{limit}:{ar_st.get('last_run_at')}:{ar_st.get('walkin_last_run_at')}:{mail_st.get('last_sent_at')}"
        cached = ledger.get_cached(cache_key, ttl_seconds=20.0)
        if cached is not None:
            return {**cached, "autorun": ar_st, "mail_digest": mail_st}

        ranked = sort_ranked_jobs(ledger.list_jobs_with_details_slim(), sort_by="similarity")
        fresher_v2 = [
            j for j in ranked
            if (j.get("breakdown") or {}).get("fresher_fit") != "experienced_only"
        ][:limit]
        legacy_preview = get_fast_legacy_feed_preview(legacy_path, limit=24) if legacy_path.is_file() else {"items": [], "total": 0}
        walkins = get_legacy_walkins(legacy_path) if legacy_path.is_file() else {"items": [], "total": 0}
        overview = get_legacy_overview(legacy_path) if legacy_path.is_file() else {"available": False}
        news = get_hiring_news(legacy_path, limit=30) if legacy_path.is_file() else {"updates": [], "announcements": [], "total": 0}
        payload = {
            "counts": ledger.get_job_counts(),
            "autorun": ar_st,
            "mail_digest": mail_st,
            "legacy": overview,
            "v2_jobs": fresher_v2,
            "legacy_jobs": legacy_preview.get("items", []),
            "walkins": walkins.get("items", [])[:60],
            "hiring_news": news,
            "companies": ledger.list_companies()[:50],
        }
        return ledger.set_cached(cache_key, payload)

    @router.post("/api/resume/match")
    async def upload_and_match_resume(
        request: Request,
        file: UploadFile = File(...),
        persist: bool = Form(default=False),
        fresher_only: bool = Form(default=True),
        limit: int = Form(default=80),
    ) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        filename = (file.filename or "resume.txt").strip()
        if Path(filename).suffix.lower() not in {".pdf", ".docx", ".txt", ".md"}:
            raise HTTPException(400, "Upload a .pdf, .docx, .txt, or .md resume.")
        raw = await file.read()
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise HTTPException(400, "Resume file must be non-empty and under 5 MB.")
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        host = request.client.host if request.client else ""
        can_persist = bool(persist and (not forwarded and host in LOOPBACK_HOSTS))
        try:
            res = await asyncio.to_thread(
                match_uploaded_resume,
                ledger,
                legacy_path,
                filename=filename,
                file_bytes=raw,
                persist=can_persist,
                fresher_only=fresher_only,
                limit=max(1, min(200, int(limit or 80))),
            )
            if can_persist:
                invalidate_legacy_caches()
            res["detected_profile"]["summary_preview"] = (
                f"Skills: {', '.join(res['detected_profile']['skills'][:10])}; "
                f"Max exp: {res['detected_profile']['max_experience_years']} yrs"
            )
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/api/agentic-apply/logs/{job_id}")
    def agentic_apply_logs(job_id: str) -> dict[str, Any]:
        return {"job_id": job_id, "logs": get_combined_dom_logs(ledger, job_id)}

    @router.get("/api/agentic-apply/screenshot/{job_id}")
    def agentic_apply_screenshot(job_id: str) -> FileResponse:
        safe_id = _safe_snap_id(job_id)
        path = (SNAPSHOTS_DIR / f"{safe_id}.png").resolve()
        if SNAPSHOTS_DIR.resolve() not in path.parents or not path.is_file():
            raise HTTPException(404, "No browser screenshot recorded for this job yet.")
        return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "no-store"})

    @router.post("/api/deploy/export-snapshot")
    def deploy_export_snapshot(request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        _require_loopback(request, "Firebase snapshot export")
        return export_firebase_aaroh_snapshot(ledger, legacy_path)

    return router
