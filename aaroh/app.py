"""FastAPI application for Aaroh Job Research MCP."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from aaroh.ats_adapters import normalize_work_mode
from aaroh.autorun import AutoRunSupervisor, autorun_background_loop
from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.fixtures import SYNTHETIC_DEMO_PROFILE
from aaroh.graph import create_run_record, execute_run, resume_run
from aaroh.legacy_routes import create_legacy_actions_router
from aaroh.legacy_bridge import (
    build_original_aaroh_profile,
    get_env_capabilities,
    get_legacy_hr_outreach,
    get_legacy_overview,
    get_legacy_sessions,
    get_legacy_walkins,
    load_env_safely,
    load_organizations_roster,
    query_legacy_opportunities,
    recompute_all_matches as _recompute_matches,
    send_telegram_digest,
    stage_job_in_chrome_queue,
    sync_legacy_workspace,
)
from aaroh.matching import (
    ENTRY_TITLE_RE,
    SENIOR_TITLE_RE,
    compute_text_similarity,
    prepare_similarity_source,
    sort_ranked_jobs,
)
from aaroh.mcp_servers.shortlist_mcp import create_shortlist_mcp_server
from aaroh.models import (
    ApplyUrlVerificationStatus,
    ListingVerificationStatus,
    NormalizedPosting,
    PortalJobImportItem,
    ProfileInput,
    RunMode,
    RunRequest,
    StatusPatch,
)
from aaroh.resume import build_profile_draft_from_resume, extract_resume_text
from aaroh.research_chat import create_chat_router
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, stable_hash
from aaroh.storage import AarohLedger, DEFAULT_DB_PATH, trim_job_for_list
from aaroh.workbook import (
    commit_workbook_import,
    export_csv_text,
    export_workbook_bytes,
    preview_legacy_sqlite_import,
    preview_workbook_import,
)

WEB_DIR = Path(__file__).resolve().parent / "web"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testclient"}


def _snapshot(
    ledger: AarohLedger,
    *,
    demo: bool,
    legacy_path: Path | None = None,
    supervisor: AutoRunSupervisor | None = None,
) -> dict[str, Any]:
    ar_st = supervisor.status() if supervisor is not None else None
    mail_st = supervisor.get_mail_digest_config() if supervisor is not None else None
    cache_key = f"snapshot:{demo}:{legacy_path}:{ar_st.get('last_run_at') if ar_st else ''}:{ar_st.get('walkin_last_run_at') if ar_st else ''}:{mail_st.get('last_sent_at') if mail_st else ''}"
    cached = ledger.get_cached(cache_key, ttl_seconds=20.0)
    if cached is not None:
        if ar_st is not None:
            return {**cached, "autorun": ar_st, "mail_digest": mail_st}
        return dict(cached)

    prof = ledger.get_profile()
    counts = ledger.get_job_counts()
    ranked_slim = sort_ranked_jobs(ledger.list_jobs_with_details_slim(), sort_by="similarity")
    v2_jobs = [j for j in ranked_slim if j.get("active")][:80]
    runs = ledger.list_runs(limit=10)
    legacy_info = {"available": False} if demo or legacy_path is None else get_legacy_overview(legacy_path)
    safe_caps = {
        "tavily_key_configured": False,
        "firecrawl_key_configured": False,
        "groq_key_configured": False,
        "openai_key_configured": False,
        "inception_key_configured": False,
        "hunter_key_configured": False,
        "telegram_configured": False,
        "gmail_smtp_configured": False,
        "dry_run": True,
        "allow_auto_submit": False,
    } if demo else get_env_capabilities()
    snap = {
        "demo": demo,
        "profile": prof["profile"] if prof else None,
        "profile_version": prof["profile_version"] if prof else None,
        "counts": counts,
        "v2_jobs": v2_jobs,
        "latest_run": runs[0] if runs else None,
        "runs": runs,
        "sources": ledger.list_sources(),
        "quotas": ledger.list_quotas(),
        "env_capabilities": safe_caps,
        "legacy": legacy_info,
    }
    if ar_st is not None:
        snap["autorun"] = ar_st
        snap["mail_digest"] = mail_st
    return ledger.set_cached(cache_key, snap)


def create_app(
    *,
    db_path: str | Path | None = None,
    demo: bool = False,
    legacy_db_path: str | Path | None = None,
) -> FastAPI:
    """Create the Aaroh FastAPI web application."""
    if not demo:
        load_env_safely()
    target_db = str(db_path or (":memory:" if demo else os.getenv("AAROH_DB_PATH") or DEFAULT_DB_PATH))
    ledger = AarohLedger(target_db)
    checkpointer = SqliteCheckpointSaver(target_db)
    legacy_path = Path(legacy_db_path or os.getenv("AUTOAPPLY_DB_PATH") or DEFAULT_DB_PATH.with_name("jobs_ledger.sqlite"))
    shortlist_mcp = create_shortlist_mcp_server(ledger, legacy_path=legacy_path)
    mcp_http_app = shortlist_mcp.streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", "34-59-2-73.sslip.io"],
        ),
    )
    active_tasks: dict[str, asyncio.Task[Any]] = {}
    supervisor = AutoRunSupervisor(ledger, checkpointer, legacy_path, demo=demo)

    if demo and not ledger.get_profile():
        ledger.save_profile(SYNTHETIC_DEMO_PROFILE)

    async def _telegram_poll_loop() -> None:
        from modules.telegram_bot import poll_telegram_commands_once
        await asyncio.sleep(20)
        while True:
            try:
                await poll_telegram_commands_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(20)

    async def _warm_startup_caches() -> None:
        try:
            await asyncio.to_thread(_snapshot, ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)
            if legacy_path.is_file():
                await asyncio.to_thread(query_legacy_opportunities, legacy_path, track="all", page=1, page_size=24, fresher_only=True, sort="similarity")
        except Exception:
            pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        bg_loops: list[asyncio.Task[Any]] = []
        if demo and not ledger.list_runs(limit=1):
            run_rec = create_run_record(ledger, RunRequest(mode=RunMode.FIXTURE, cities=["Bengaluru"]))
            await execute_run(ledger, checkpointer, run_rec["run_id"], worker_id="demo-startup")
        elif not demo and not os.getenv("PYTEST_CURRENT_TEST"):
            bg_loops.append(asyncio.create_task(_warm_startup_caches()))
            if os.getenv("DISABLE_SCHEDULER", "false").lower() != "true":
                bg_loops.append(asyncio.create_task(autorun_background_loop(supervisor)))
                if os.getenv("DRY_RUN", "true").lower() == "false" and os.getenv("TG_BOT_TOKEN") and os.getenv("TG_CHAT_ID"):
                    bg_loops.append(asyncio.create_task(_telegram_poll_loop()))
        try:
            async with shortlist_mcp.session_manager.run():
                yield
        finally:
            for t in bg_loops:
                t.cancel()
            for task in list(active_tasks.values()):
                task.cancel()
            checkpointer.close()
            ledger.close()

    app = FastAPI(
        title="Aaroh Job Research MCP",
        version="2.1.0",
        lifespan=lifespan,
    )
    app.state.ledger = ledger
    app.state.checkpointer = checkpointer
    app.state.demo = demo
    app.state.active_tasks = active_tasks
    app.state.autorun = supervisor

    default_origins = "https://autoapply-jobs.web.app,https://autoapply-jobs.firebaseapp.com"
    cors_origins = [
        o.strip().rstrip("/")
        for o in (os.getenv("AAROH_ALLOWED_ORIGINS") or os.getenv("AUTOAPPLY_ALLOWED_ORIGINS") or default_origins).split(",")
        if o.strip()
    ]

    @app.middleware("http")
    async def security_and_auth_middleware(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        origin = request.headers.get("origin")
        if origin and request.method in {"POST", "PATCH", "PUT", "DELETE"}:
            if urlsplit(origin).netloc != request.url.netloc and origin.rstrip("/") not in set(cors_origins):
                return Response(
                    content=json.dumps({"detail": "Origin is not allowed for this workspace."}),
                    status_code=403,
                    media_type="application/json",
                )

        token = (os.getenv("AAROH_ACCESS_TOKEN") or os.getenv("AUTOAPPLY_ACCESS_TOKEN") or "").strip()
        public_paths = {"/api/public/feed", "/api/resume/match", "/api/agentic-apply/crawl"}
        if request.url.path not in {"/", "/healthz"} and not request.url.path.startswith(("/static/", "/web/")):
            auth_hdr = request.headers.get("authorization", "")
            supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
            forwarded = request.headers.get("x-forwarded-for", "").strip()
            local = request.client is not None and request.client.host in LOOPBACK_HOSTS and not forwarded
            is_public_open = (not token) and (not demo) and (request.url.path in public_paths)
            if (token and not hmac.compare_digest(supplied, token)) or (not token and not local and not demo and not is_public_open):
                return Response(
                    content=json.dumps({"detail": "Valid bearer token required."}),
                    status_code=401,
                    media_type="application/json",
                )

        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; connect-src 'self' https://34-59-2-73.sslip.io; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        return response

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    app.mount("/web", StaticFiles(directory=str(WEB_DIR)), name="web")
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    app.mount("/mcp", mcp_http_app)
    app.include_router(create_chat_router(ledger, demo=demo, legacy_path=legacy_path))
    app.include_router(create_legacy_actions_router(ledger, supervisor, demo=demo, legacy_path=legacy_path))

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "demo": demo}

    @app.get("/", response_class=HTMLResponse)
    def index() -> FileResponse:
        return FileResponse(str(WEB_DIR / "index.html"))

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        return _snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)

    # ---- Profile & Resume ----

    @app.post("/profiles")
    @app.post("/api/profile")
    def save_profile(profile: ProfileInput) -> dict[str, Any]:
        saved = ledger.save_profile(profile)
        _recompute_matches(ledger, profile, saved["profile_version"])
        return {"saved": saved, **_snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)}

    @app.post("/profiles/demo")
    @app.post("/api/profile/demo")
    async def load_demo_profile() -> dict[str, Any]:
        saved = ledger.save_profile(SYNTHETIC_DEMO_PROFILE)
        _recompute_matches(ledger, SYNTHETIC_DEMO_PROFILE, saved["profile_version"])
        return {"saved": saved, **_snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)}

    @app.get("/profiles/original")
    def preview_original_profile() -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "The demo uses a synthetic profile.")
        try:
            profile_obj, meta = build_original_aaroh_profile(extract_pdf=True)
        except (OSError, ValueError) as exc:
            raise HTTPException(404, "The original Aaroh profile is unavailable.") from exc
        return {**profile_obj.model_dump(), "meta": meta}

    @app.post("/profiles/original/sync")
    @app.post("/api/legacy/sync")
    def sync_original_workspace(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Legacy workspace sync is disabled in demo mode.")
        body = payload or {}
        try:
            limit = max(10, min(500, int(body.get("limit") or 120)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "Invalid sync limit.") from exc
        result = sync_legacy_workspace(ledger, legacy_path, jobs_limit=limit)
        return {"sync": result, **_snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)}

    @app.post("/profiles/resume")
    @app.post("/api/resume")
    async def upload_resume(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            text = extract_resume_text(file.filename or "resume.txt", raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_profile_draft_from_resume(text)

    @app.post("/profiles/resume-text")
    def parse_resume_text(payload: dict[str, str]) -> dict[str, Any]:
        text = (payload.get("resume_text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Paste résumé text to extract skills.")
        return build_profile_draft_from_resume(text[:100_000])

    # ---- Runs & SSE Progress ----

    @app.post("/runs")
    async def start_run(request: RunRequest, sync: bool = Query(default=False)) -> dict[str, Any]:
        if demo:
            if request.mode != RunMode.FIXTURE:
                raise HTTPException(400, "Demo mode only permits fixture replay runs.")
            request = request.model_copy(update={"enable_firecrawl_fallback": False, "enable_hunter_enrichment": False})
        try:
            run = create_run_record(ledger, request)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        run_id = run["run_id"]
        if sync:
            claimed = ledger.claim_next_run("sync-api") or run
            completed = await execute_run(ledger, checkpointer, claimed["run_id"], worker_id="sync-api")
            return completed
        if run["status"] == "queued" and run_id not in active_tasks:
            async def _runner() -> None:
                try:
                    ledger.claim_next_run("web-bg")
                    await execute_run(ledger, checkpointer, run_id, worker_id="web-bg")
                finally:
                    active_tasks.pop(run_id, None)

            active_tasks[run_id] = asyncio.create_task(_runner())
        return run

    @app.get("/runs")
    def list_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"runs": ledger.list_runs(limit=limit)}

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        run = ledger.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")
        return {**run, "events": ledger.list_run_events(run_id)}

    @app.post("/runs/{run_id}/cancel")
    def cancel_run(run_id: str) -> dict[str, Any]:
        run = ledger.request_cancel_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")
        return run

    @app.post("/runs/{run_id}/resume")
    async def resume_existing_run(run_id: str) -> dict[str, Any]:
        run = ledger.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")
        return await resume_run(ledger, checkpointer, run_id)

    @app.get("/runs/{run_id}/events")
    async def stream_run_events(run_id: str, request: Request):
        if not ledger.get_run(run_id):
            raise HTTPException(status_code=404, detail="Run not found.")

        async def event_stream():
            last_id = 0
            for _ in range(480):
                if await request.is_disconnected():
                    break
                events = ledger.list_run_events(run_id, after_id=last_id)
                for ev in events:
                    last_id = ev["event_id"]
                    yield f"id: {last_id}\nevent: {ev['event_type']}\ndata: {json.dumps(ev)}\n\n"
                run = ledger.get_run(run_id)
                if run and run["status"] in {"completed", "partial", "failed", "cancelled"} and not ledger.list_run_events(run_id, after_id=last_id):
                    yield f"event: done\ndata: {json.dumps({'run_id': run_id, 'status': run['status']})}\n\n"
                    return
                await asyncio.sleep(0.25)
            yield f"event: done\ndata: {json.dumps({'run_id': run_id, 'status': 'timeout'})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---- Jobs, Evidence, Tracker & Portal Import ----

    @app.get("/jobs")
    def list_jobs(
        eligibility: str = Query(default="all"),
        status: str = Query(default="all"),
        recency: str = Query(default="all"),
        fresher_only: bool = Query(default=False),
        sort: str = Query(default="similarity"),
        q: str = Query(default="", max_length=200),
        include_inactive: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        term = q.strip().lower()
        jobs_key = f"jobs:{eligibility}:{status}:{recency}:{fresher_only}:{sort}:{term}:{include_inactive}:{limit}:{offset}"
        cached = ledger.get_cached(jobs_key, ttl_seconds=20.0)
        if cached is not None:
            return cached
        raw_jobs = ledger.list_jobs_with_details() if term else ledger.list_jobs_with_details_slim()
        ranked = sort_ranked_jobs(raw_jobs, sort_by=sort)
        q_src = prepare_similarity_source(term) if term else None
        scored_matches: list[tuple[float, dict[str, Any]]] = []
        for job in ranked:
            if not include_inactive and not job.get("active") and job.get("tracker_status") == "new":
                continue
            bd = job.get("breakdown") or {}
            job_elig = job.get("match_eligibility") or bd.get("eligibility") or "review_needed"
            if eligibility != "all" and job_elig != eligibility:
                continue
            if status != "all" and job.get("tracker_status") != status:
                continue
            if recency != "all" and (bd.get("recency_bucket") or "unknown") != recency:
                continue
            title_str = str(job.get("title") or "")
            senior_title = bool(SENIOR_TITLE_RE.search(title_str) and not ENTRY_TITLE_RE.search(title_str))
            if fresher_only and (bd.get("fresher_fit") == "experienced_only" or senior_title):
                continue
            q_sim = 0.0
            if term:
                skills_text = " ".join(bd.get("matched_skills", []))
                blob = " ".join(str(job.get(k) or "") for k in ("title", "company", "location", "description")) + " " + skills_text
                q_sim = compute_text_similarity(
                    term,
                    title_str,
                    f"{job.get('company') or ''} {job.get('location') or ''} {skills_text} {str(job.get('description') or '')[:5000]}",
                    precomputed_src=q_src,
                )
                if term not in blob.lower() and q_sim < 12.0:
                    continue
            scored_matches.append((q_sim, job))
        if term and sort == "similarity":
            scored_matches.sort(
                key=lambda pair: (
                    0 if (pair[1].get("match_eligibility") or (pair[1].get("breakdown") or {}).get("eligibility")) != "ineligible" else 1,
                    -(pair[0] * 1.4 + float((pair[1].get("breakdown") or {}).get("similarity_score") or 0.0)),
                )
            )
        filtered = [job for _, job in scored_matches]
        page_items = [trim_job_for_list(job) if term else job for job in filtered[offset : offset + limit]]
        return ledger.set_cached(jobs_key, {"total": len(filtered), "offset": offset, "items": page_items})

    @app.get("/jobs/{job_id}/evidence")
    def get_job_evidence(job_id: str) -> dict[str, Any]:
        detail = ledger.get_job_detail(job_id)
        if not detail:
            raise HTTPException(status_code=404, detail="Job not found.")
        return detail

    @app.patch("/jobs/{job_id}/status")
    def patch_job_status(job_id: str, patch: StatusPatch) -> dict[str, Any]:
        try:
            updated = ledger.set_tracker_status(
                job_id,
                patch.status,
                note=patch.note,
                recorded_by=patch.recorded_by,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"updated": updated, **_snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)}

    @app.post("/jobs/import")
    def import_portal_jobs(payload: dict[str, Any]) -> dict[str, Any]:
        items_raw = payload.get("jobs")
        if not isinstance(items_raw, list) or not (1 <= len(items_raw) <= 20):
            raise HTTPException(status_code=400, detail="Import between 1 and 20 listings at a time.")
        postings: list[NormalizedPosting] = []
        for raw in items_raw:
            try:
                item = PortalJobImportItem(**raw)
            except (ValidationError, TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"Invalid portal listing: {exc}") from exc
            if not is_public_http_url(item.url, https_only=True):
                raise HTTPException(status_code=400, detail="Enter a public HTTPS link to the portal listing.")
            canon = canonicalize_url(item.url)
            host = extract_registrable_domain(canon)
            jid = f"portal:{stable_hash(canon, 20)}"
            cid = f"co-{stable_hash((item.company or host).lower(), 10)}"
            postings.append(
                NormalizedPosting(
                    job_id=jid,
                    source_id=f"portal:{host}",
                    company_id=cid,
                    company=item.company or host,
                    company_domain=host,
                    title=item.title.strip(),
                    location=item.location.strip(),
                    work_mode=normalize_work_mode(item.workplace, item.location),  # type: ignore[arg-type]
                    description=item.description.strip(),
                    official_apply_url=item.url.strip(),
                    source_url=canon,
                    posted_at=item.posted_at,
                    posted_at_precision="exact" if item.posted_at else "unknown",
                    listing_verification=ListingVerificationStatus.UNVERIFIED_LEAD,
                    apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
                    snapshot_completeness="lead_only",
                    imported=True,
                )
            )
        ledger.upsert_jobs_direct(postings)
        prof = ledger.get_profile()
        if prof:
            _recompute_matches(ledger, ProfileInput(**prof["profile"]), prof["profile_version"])
        return {"imported": [p.model_dump() for p in postings], **_snapshot(ledger, demo=demo, legacy_path=legacy_path, supervisor=supervisor)}

    # ---- Companies, Sources, Telemetry, Aliases ----

    @app.get("/companies")
    def list_companies() -> dict[str, Any]:
        return {"companies": ledger.list_companies()}

    @app.get("/sources")
    def list_sources() -> dict[str, Any]:
        return {"sources": ledger.list_sources()}

    @app.get("/contacts")
    def list_contacts() -> dict[str, Any]:
        return {"contacts": ledger.list_contacts()}

    @app.get("/telemetry")
    def list_telemetry(run_id: str | None = None) -> dict[str, Any]:
        return {"events": ledger.list_telemetry(run_id=run_id), "quotas": ledger.list_quotas()}

    @app.get("/aliases/review")
    def list_aliases_review() -> dict[str, Any]:
        return {"aliases": ledger.list_ambiguous_aliases()}

    # ---- Exports & Migrations ----

    @app.get("/exports/shortlist.xlsx")
    def download_xlsx() -> Response:
        data = export_workbook_bytes(ledger)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="aaroh-shortlist.xlsx"'},
        )

    @app.get("/exports/shortlist.csv")
    def download_csv() -> Response:
        csv_data = export_csv_text(ledger)
        return Response(
            content=csv_data.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="aaroh-shortlist.csv"'},
        )

    @app.post("/migrations/workbook/preview")
    async def preview_xlsx_upload(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            return preview_workbook_import(ledger, raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Workbook preview failed: {exc}") from exc

    @app.post("/migrations/workbook/commit")
    def commit_import(preview: dict[str, Any]) -> dict[str, Any]:
        try:
            res = commit_workbook_import(ledger, preview)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Workbook commit failed: {exc}") from exc
        prof = ledger.get_profile()
        if prof:
            _recompute_matches(ledger, ProfileInput(**prof["profile"]), prof["profile_version"])
        return res

    @app.post("/migrations/legacy-sqlite/preview")
    def preview_legacy_sqlite(payload: dict[str, Any]) -> dict[str, Any]:
        if demo:
            raise HTTPException(status_code=404, detail="Legacy SQLite preview is disabled in demo mode.")
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            raise HTTPException(status_code=400, detail="Provide the path to the legacy SQLite database.")
        try:
            limit = max(1, min(500, int(payload.get("limit") or 100)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid preview limit.") from exc
        allowed_root = (DEFAULT_DB_PATH.parent).resolve()
        candidate = (DEFAULT_DB_PATH.parents[1] / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
        if candidate != legacy_path.resolve() and allowed_root not in candidate.parents:
            raise HTTPException(status_code=400, detail="Legacy SQLite path must reside inside the workspace db/ directory.")
        try:
            return preview_legacy_sqlite_import(ledger, candidate, limit=limit)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---- Legacy Unified Capabilities (Walk-Ins, Tracks, Org Roster, HR Outreach, Chrome Staging, Telegram) ----

    @app.get("/api/legacy/walkins")
    def legacy_walkins(
        city: str = Query(default="", max_length=80),
        q: str = Query(default="", max_length=150),
        verified_only: bool = Query(default=False),
    ) -> dict[str, Any]:
        if demo:
            return {"items": [], "total": 0, "stats": {}, "available": False}
        return get_legacy_walkins(legacy_path, city=city, query=q, verified_only=verified_only)

    @app.post("/api/legacy/walkins/refresh")
    async def refresh_legacy_walkins(background: BackgroundTasks) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        from modules.scout_service import run_cycle

        background.add_task(run_cycle, force=True)
        return {"status": "requested", "message": "Legacy source & walk-in scout started in background."}

    @app.get("/api/legacy/opportunities")
    def legacy_opportunities(
        track: str = Query(default="all", max_length=40),
        q: str = Query(default="", max_length=150),
        page: int = Query(default=1, ge=1, le=5000),
        page_size: int = Query(default=24, ge=1, le=60),
        fresher_only: bool = Query(default=True),
        sort: str = Query(default="similarity", max_length=30),
    ) -> dict[str, Any]:
        if demo:
            return {"items": [], "total": 0, "page": 1, "page_size": page_size, "pages": 1, "available": False}
        saved = ledger.get_profile()
        active_profile = ProfileInput.model_validate(saved["profile"]) if saved else build_original_aaroh_profile(extract_pdf=False)[0]
        return query_legacy_opportunities(
            legacy_path,
            track=track,
            q=q,
            page=page,
            page_size=page_size,
            fresher_only=fresher_only,
            sort=sort,
            profile=active_profile,
        )

    @app.get("/api/legacy/organizations")
    def legacy_organizations(
        q: str = Query(default="", max_length=120),
        city: str = Query(default="", max_length=80),
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        if demo:
            return {"items": [], "total": 0, "offset": 0, "limit": limit, "target_companies": []}
        return load_organizations_roster(q=q, city=city, limit=limit, offset=offset)

    @app.get("/api/legacy/hr-outreach")
    def legacy_hr_outreach(limit: int = Query(default=100, ge=1, le=300)) -> dict[str, Any]:
        if demo:
            return {"items": [], "total": 0, "dry_run": True, "available": False}
        return get_legacy_hr_outreach(legacy_path, limit=limit)

    @app.get("/api/legacy/sessions")
    def legacy_sessions(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        if demo:
            return {"items": [], "total": 0, "allow_auto_submit": False, "available": False}
        return get_legacy_sessions(legacy_path, limit=limit)

    @app.post("/api/legacy/stage/{job_id}")
    def legacy_stage_job(job_id: str, request: Request) -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        if not request.client or request.client.host not in LOOPBACK_HOSTS:
            raise HTTPException(403, "Chrome staging can only be triggered from localhost.")
        try:
            return stage_job_in_chrome_queue(job_id, legacy_path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except SQLAlchemyError as exc:
            raise HTTPException(503, f"Database unavailable for Chrome staging: {type(exc).__name__}") from exc

    @app.post("/api/alerts/telegram-digest")
    async def trigger_telegram_digest() -> dict[str, Any]:
        if demo:
            raise HTTPException(404, "Disabled in demo mode.")
        return await send_telegram_digest(ledger, legacy_path)

    return app


def main() -> None:
    import uvicorn

    load_env_safely()
    demo = "--demo" in sys.argv
    port = int(os.getenv("AAROH_PORT", "8090"))
    host = os.getenv("AAROH_HOST", "127.0.0.1")
    app = create_app(demo=demo)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
