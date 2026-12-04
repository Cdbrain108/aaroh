import os
import json
import asyncio
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from typing import Dict, Any, List, Optional

from fastapi import FastAPI, Request, UploadFile, File, Header, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from dotenv import load_dotenv

from db.database import (
    init_db,
    get_pipeline_stats,
    get_all_jobs,
    get_job_by_id,
    get_all_hr_outreach,
    get_dom_logs_for_job,
    update_hr_outreach_status,
    upsert_job,
    clear_all_data
)
from modules.data_generator import generate_demo_pipeline_data
from modules.job_scout import run_live_scout_and_score, sync_jobs_from_remote_payload
from modules.live_dom_applier import apply_to_job, run_live_dom_auto_apply_batch, open_login_setup_browser
from modules.hr_outreach import send_cold_email, discover_and_draft_outreach_for_job
from modules.telegram_bot import (
    send_telegram_message,
    alert_stage1_cycle_started,
    alert_stage2_discovery_summary,
    alert_stage3_dom_application,
    alert_stage4_hr_outreach,
    alert_demo_data_generated,
    poll_telegram_commands_once
)

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(BASE_DIR, "config")
CANDIDATE_PATH = os.path.join(CONFIG_DIR, "candidate_profile.json")
RESUME_PATH = os.path.join(CONFIG_DIR, "Resume.pdf")
SAMPLE_RESUME_PATH = os.path.join(CONFIG_DIR, "sample_resume.pdf")

templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

# Scheduler state & Persistence
SCHEDULER_STATE_FILE = os.path.join(CONFIG_DIR, "scheduler_state.json")
cycle_lock = asyncio.Lock()
scheduler_interval_hours = int(os.getenv("SCHEDULER_INTERVAL_HOURS", "6"))
scheduler_interval_minutes = scheduler_interval_hours * 60
scheduler_interval_hours = max(1, scheduler_interval_minutes // 60)
scheduler_is_running = True
scheduler_is_cycling = False
sync_bridge_token = os.getenv("SYNC_BRIDGE_TOKEN", "")


def load_scheduler_state() -> Dict[str, Any]:
    if os.path.exists(SCHEDULER_STATE_FILE):
        try:
            with open(SCHEDULER_STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "last_run_iso": None,
        "next_run_iso": None,
        "is_cycling": False,
        "interval_hours": scheduler_interval_hours,
        "last_run_status": "IDLE"
    }


def save_scheduler_state(state: Dict[str, Any]):
    try:
        with open(SCHEDULER_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"Error saving scheduler state: {e}")


async def scheduled_pipeline_cycle():
    global scheduler_is_cycling
    from modules.scout_service import run_cycle
    if cycle_lock.locked():
        return {'status':'already_running'}
    async with cycle_lock:
        scheduler_is_cycling = True
        try:
            return await run_cycle()
        finally:
            scheduler_is_cycling = False


async def background_telegram_listener():
    """Polls Telegram commands every 15 seconds"""
    while True:
        try:
            await poll_telegram_commands_once()
        except Exception:
            pass
        await asyncio.sleep(15)


@asynccontextmanager
async def lifespan(app: FastAPI):
    import contextlib
    from modules.scout_service import run_forever
    init_db()
    try:
        from modules.walkin_scout import seed_walkin_drives
        seed_walkin_drives()
    except Exception as e_w:
        print(f"[Warning] Walkin scout init failed: {e_w}")
    tasks = []
    if os.getenv("DISABLE_SCHEDULER", "false").lower() != "true":
        tasks.append(asyncio.create_task(run_forever()))
        if os.getenv("DRY_RUN", "false").lower() != "true" and os.getenv("TG_CHAT_ID"):
            tasks.append(asyncio.create_task(background_telegram_listener()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="AutoApply-MCP",
    description="Autonomous Job Discovery, 4-Factor Selection Scoring & Live DOM Auto-Application Platform",
    version="2.4.0",
    lifespan=lifespan
)

from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=500)

from modules.workspace_auth import install_workspace_auth
install_workspace_auth(app)

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

try:
    from modules.dashboard_api import create_dashboard_router
    app.include_router(create_dashboard_router())
except Exception as e_dash:
    print(f"[Warning] Failed to mount dashboard_api router: {e_dash}")



# UI Route
@app.get("/", response_class=HTMLResponse)
async def serve_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/live_application/{job_id}", response_class=HTMLResponse)
async def serve_live_application(request: Request, job_id: str):
    job = get_job_by_id(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return templates.TemplateResponse(request=request, name="live_ats_form.html", context={"job": job})


# API Endpoints
@app.get("/api/stats")
async def get_stats():
    return JSONResponse(get_pipeline_stats())


@app.get("/api/jobs")
async def list_jobs(status: Optional[str] = None):
    jobs = get_all_jobs(status=status)
    return JSONResponse(jobs)


@app.get("/api/walkins")
def list_walkins(city: str = "", q: str = "", verified_only: bool = False):
    from modules.walkin_scout import get_all_walkin_drives, get_walkin_statistics
    from db.database import DB_PATH
    items = get_all_walkin_drives(city=city, query=q, verified_only=verified_only, db_path=DB_PATH)
    return {"items": items, "total": len(items), "stats": get_walkin_statistics(db_path=DB_PATH)}


@app.get("/api/jobs/{job_id}")
async def get_single_job(job_id: str):
    job = get_job_by_id(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse(job)


_cached_profile = None
_cached_profile_ts = 0


@app.post("/api/walkins/refresh")
async def refresh_walkin_drives_endpoint():
    from modules.walkin_scout import harvest_live_walkin_drives
    res = await harvest_live_walkin_drives()
    return JSONResponse(res)



@app.post("/api/sessions/enqueue/{job_id}")
async def enqueue_session_endpoint(job_id: str):
    """
    Enqueues an approved job for the local Chrome automation worker to claim and stage.
    """
    from db.database import enqueue_application_session
    res = enqueue_application_session(job_id)
    return JSONResponse(res)


@app.get("/api/sessions")
async def get_application_sessions_endpoint(status: Optional[str] = None):
    """
    Returns list of application sessions for the local worker / UI handoff console.
    """
    from db.database import SessionLocal, ApplicationSession
    db = SessionLocal()
    try:
        q = db.query(ApplicationSession)
        if status:
            q = q.filter(ApplicationSession.status == status)
        sessions = q.order_by(ApplicationSession.created_at.desc()).limit(50).all()
        return JSONResponse([s.to_dict() for s in sessions])
    finally:
        db.close()


@app.get("/api/sessions/{session_id}/events")
async def stream_session_events(session_id: str):
    """
    Server-Sent Events (SSE) endpoint to stream live status and progress of an application session.
    """
    from fastapi.responses import StreamingResponse
    from db.database import SessionLocal, ApplicationSession

    async def event_generator():
        last_event_count = 0
        for _ in range(60):
            db = SessionLocal()
            try:
                sess = db.query(ApplicationSession).filter(ApplicationSession.session_id == session_id).first()
                if sess:
                    ev_list = json.loads(sess.event_log) if sess.event_log else []
                    if len(ev_list) > last_event_count or _ == 0:
                        last_event_count = len(ev_list)
                        data = {
                            "session_id": sess.session_id,
                            "job_id": sess.job_id,
                            "status": sess.status,
                            "worker_id": sess.worker_id,
                            "events": ev_list
                        }
                        yield f"data: {json.dumps(data)}\n\n"
                    if sess.status in ["CONFIRMED_SUBMITTED", "FAILED"]:
                        break
            finally:
                db.close()
            await asyncio.sleep(1)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@app.get("/api/hr_outreach")
async def list_hr_outreach():
    records = get_all_hr_outreach()
    return JSONResponse(records)


class DOMEventRequest(BaseModel):
    step_number: int
    step_name: str
    action_type: str
    selector_or_agent_id: str
    input_value: Optional[str] = ""
    notes: Optional[str] = ""
    result_status: Optional[str] = "success"


@app.get("/api/dom_logs/{job_id}")
async def get_dom_logs(job_id: str):
    logs = get_dom_logs_for_job(job_id)
    return JSONResponse(logs)


@app.post("/api/record_dom_event/{job_id}")
async def record_dom_event(job_id: str, req: DOMEventRequest):
    add_dom_log(
        job_id=job_id,
        step_number=req.step_number,
        step_name=req.step_name,
        action_type=req.action_type,
        selector_or_agent_id=req.selector_or_agent_id,
        input_value=req.input_value,
        distilled_snapshot={},
        result_status=req.result_status,
        notes=req.notes
    )
    if req.action_type == "pause_human_review":
        update_job_status(job_id, "PAUSED_FOR_HUMAN_REVIEW", application_steps=req.step_number)
    return JSONResponse({"status": "recorded"})


@app.post("/api/generate_demo_data")
async def trigger_demo_data():
    # Never seed broken synthetic jobs; run live scout with 100% link verification
    res = await run_live_scout_and_score()
    asyncio.create_task(alert_stage2_discovery_summary(res.get("total_scraped", 0), res.get("high_odds_matches", 0)))
    return JSONResponse(res)


@app.post("/api/verify_links")
async def verify_all_links_endpoint():
    """
    Audits every job in the database, verifies active status, and updates availability_status non-destructively.
    """
    from modules.url_validator import audit_and_update_job_availability
    res = await audit_and_update_job_availability(concurrency=8)
    return JSONResponse(res)


@app.post("/api/run_scout")
async def trigger_live_scout():
    from modules.scout_service import run_cycle
    res = await run_cycle(force=True)
    asyncio.create_task(alert_stage2_discovery_summary(res.get("total_scraped", 0), res.get("high_odds_matches", 0)))
    return JSONResponse(res)


@app.post("/api/search_linkedin")
async def trigger_linkedin_search(role: Optional[str] = "Junior Generative AI Engineer", location: Optional[str] = "Bengaluru, India"):
    from modules.job_scout import search_linkedin_jobs_pipeline
    res = await search_linkedin_jobs_pipeline(search_role=role, location=location, results_wanted=10)
    asyncio.create_task(alert_stage2_discovery_summary(res.get("total_discovered", 0), len(res.get("top_matches", []))))
    return JSONResponse(res)



class DirectUrlRequest(BaseModel):
    url: str

@app.post("/api/apply_direct_url")
async def apply_direct_url_endpoint(req: DirectUrlRequest):
    url = req.url.strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="Invalid URL. Please enter a full http/https link.")
    
    import hashlib
    from urllib.parse import urlparse
    domain = urlparse(url).netloc.replace("www.", "")
    company = domain.split(".")[0].capitalize()
    job_id = f"direct_{hashlib.md5(url.encode()).hexdigest()[:10]}"

    from db.database import SessionLocal, JobPosting
    with SessionLocal() as db:
        existing = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if not existing:
            job = JobPosting(
                job_id=job_id,
                title="Direct Web Application",
                company=company,
                location="Direct URL",
                job_url=url,
                portal="Direct",
                track="india",
                description="Live application initiated from URL bar.",
                selection_score=95.0,
                status="IN_PROGRESS",
                availability_status="OPEN",
                eligibility_status="ELIGIBLE"
            )
            db.add(job)
            db.commit()

    from modules.live_dom_applier import apply_to_job
    res = await apply_to_job(job_id, headless=False)
    return JSONResponse(res)

@app.post("/api/apply_job/{job_id}")
async def apply_single_job_endpoint(job_id: str, headless: Optional[bool] = None):
    if headless is None:
        headless_mode = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"
    else:
        headless_mode = headless
    res = await apply_to_job(job_id, headless=headless_mode)
    job = get_job_by_id(job_id)
    if job:
        asyncio.create_task(alert_stage3_dom_application(
            company=job["company"],
            role=job["title"],
            score=job["selection_score"],
            steps_count=res.get("steps_completed", 0),
            final_status=res.get("final_status", "PAUSED_FOR_HUMAN_REVIEW"),
            job_url=job["job_url"]
        ))
    return JSONResponse(res)


@app.post("/api/batch_dom_apply")
async def batch_dom_apply_endpoint():
    headless_mode = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"
    res = await run_live_dom_auto_apply_batch(headless=headless_mode)
    return JSONResponse(res)


@app.post("/api/open_chrome_setup")
async def open_chrome_setup_endpoint():
    res = await open_login_setup_browser()
    return JSONResponse(res)


class EmailSendRequest(BaseModel):
    body: Optional[str] = None


@app.post("/api/send_hr_email/{outreach_id}")
async def send_hr_email_endpoint(outreach_id: int, req: EmailSendRequest):
    records = get_all_hr_outreach()
    rec = next((r for r in records if r["id"] == outreach_id), None)
    if not rec:
        raise HTTPException(status_code=404, detail="HR record not found")

    body_to_send = req.body or rec["email_body"]
    res = send_cold_email(rec["email"], rec["email_subject"], body_to_send, RESUME_PATH)
    if res.get("status") == "SENT":
        update_hr_outreach_status(outreach_id, "SENT")

    return JSONResponse(res)


@app.get("/api/candidate_profile")
def get_candidate_profile():
    global _cached_profile, _cached_profile_ts
    import time
    now = time.time()
    if _cached_profile is not None and (now - _cached_profile_ts) < 300.0:
        return _cached_profile
    from modules.candidate import load_candidate_profile
    _cached_profile = load_candidate_profile()
    _cached_profile_ts = now
    return _cached_profile


@app.post("/api/candidate_profile")
async def update_candidate_profile(request: Request):
    global _cached_profile
    from modules.candidate import merge_profile
    try:
        merge_profile(await request.json())
        _cached_profile = None
    except ValueError as error:
        raise HTTPException(400, str(error))
    return {"status":"saved"}


@app.post("/api/upload_resume")
async def upload_resume(file: UploadFile = File(...)):
    from modules.candidate import merge_profile, resume_metadata
    from pathlib import Path
    import uuid
    if not (file.filename or '').lower().endswith('.pdf'):
        raise HTTPException(400, 'Only PDF files allowed.')
    content = await file.read(10_000_001)
    if len(content) > 10_000_000:
        raise HTTPException(400, 'Resume must be under 10 MB.')
    temporary = Path(CONFIG_DIR) / ('resume-upload-'+uuid.uuid4().hex+'.pdf')
    try:
        temporary.write_bytes(content)
        metadata = resume_metadata(str(temporary))
        temporary.replace(RESUME_PATH)
        merge_profile({'documents':{'resume_path':'config/Resume.pdf','resume_sha256':metadata['sha256']}})
    except ValueError as error:
        raise HTTPException(400, str(error))
    finally:
        temporary.unlink(missing_ok=True)
    return {'status':'success','filename':file.filename,'sha256':metadata['sha256']}


@app.get("/api/download_resume")
async def download_resume():
    from modules.candidate import resume_metadata
    try:
        metadata=resume_metadata()
    except ValueError as error:
        raise HTTPException(404,str(error))
    return FileResponse(metadata['path'],media_type='application/pdf',filename=metadata['filename'])


@app.get("/api/live_screenshot/{job_id}")
async def get_live_screenshot_endpoint(job_id: str):
    snap_dir = os.path.join(BASE_DIR, "db", "live_snapshots")
    target = os.path.join(snap_dir, f"{job_id}.png")
    if os.path.exists(target):
        return FileResponse(
            target,
            media_type="image/png",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
        )
    raise HTTPException(status_code=404, detail="No screenshot available yet")


@app.get("/api/proxy_view")
async def proxy_view_endpoint(url: str):
    """
    Renders external job application pages inside the dashboard split-view iframe
    by removing frame-blocking headers and injecting relative base tags.
    """
    if not url or not url.startswith("http"):
        raise HTTPException(status_code=400, detail="Invalid URL")

    import httpx
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }
    try:
        async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=12.0, verify=False) as client:
            resp = await client.get(url)
            content_type = resp.headers.get("content-type", "text/html")
            if "text/html" not in content_type:
                return Response(content=resp.content, media_type=content_type)

            html_text = resp.text
            base_url = str(resp.url)
            base_tag = f'<base href="{base_url}">'
            if "<head>" in html_text:
                html_text = html_text.replace("<head>", f"<head>\n{base_tag}", 1)
            elif "<HEAD>" in html_text:
                html_text = html_text.replace("<HEAD>", f"<HEAD>\n{base_tag}", 1)
            else:
                html_text = base_tag + html_text

            html_text = re.sub(r'top\.location\s*=\s*self\.location', 'console.log("framebust removed")', html_text)

            return Response(
                content=html_text,
                media_type="text/html",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Content-Security-Policy": ""
                }
            )
    except Exception as e:
        return Response(
            content=f"""
            <html>
                <body style="background:#0f172a; color:#94a3b8; font-family:sans-serif; padding:40px; text-align:center;">
                    <h3 style="color:#f8fafc;">Live Webview Proxy Notice</h3>
                    <p>Could not proxy {url}: {str(e)}</p>
                    <p><a href="{url}" target="_blank" style="color:#38bdf8;">Click here to open directly in browser</a></p>
                </body>
            </html>
            """,
            media_type="text/html"
        )





@app.post("/api/test_telegram")
async def test_telegram_endpoint():
    res = await alert_stage1_cycle_started(["Generative AI Engineer", "Agentic AI Developer"], scheduler_interval_hours)
    stats = get_pipeline_stats()
    await alert_demo_data_generated(stats)
    return JSONResponse({"status": "dispatched", "detail": res})


@app.get("/api/scheduler/status")
async def get_scheduler_status():
    from modules.scout_service import load_runtime, seconds_until_due
    from modules.discovery_settings import load_discovery_settings
    state = load_runtime()
    settings = load_discovery_settings()
    from modules.worker_health import health_projection
    health = health_projection()
    return {**state, 'worker': health, "is_running": settings.enabled and health['status'] == 'online',
            "is_cycling": state.get('status') == 'running', "interval_hours": settings.break_seconds / 3600,
            "work_window_seconds": settings.work_window_seconds, "break_seconds": settings.break_seconds,
            "last_run_iso": state.get('started_at'), "next_run_iso": state.get('next_run_at'),
            "seconds_remaining": seconds_until_due()}


@app.post("/api/scheduler/toggle")
async def toggle_scheduler():
    from modules.discovery_settings import load_discovery_settings, save_discovery_settings
    settings = save_discovery_settings({'enabled': not load_discovery_settings().enabled})
    return {'running': settings.enabled}


class IntervalRequest(BaseModel):
    hours: int


@app.post("/api/scheduler/interval")
async def set_scheduler_interval(req: IntervalRequest):
    from modules.discovery_settings import save_discovery_settings
    from modules.scout_service import load_runtime, save_runtime
    settings = save_discovery_settings({'break_seconds': max(1, min(24, req.hours)) * 3600})
    state = load_runtime()
    state['next_run_at'] = (datetime.now(timezone.utc) + timedelta(seconds=settings.break_seconds)).isoformat()
    save_runtime(state)
    return {'status': 'updated', 'break_seconds': settings.break_seconds, 'next_run_iso': state['next_run_at']}


@app.post("/api/scheduler/run_cycle")
async def trigger_cycle_now(bg: BackgroundTasks):
    bg.add_task(scheduled_pipeline_cycle)
    return {'status': 'requested', 'message': 'Discovery requested; Activity shows actual cycle progress.'}


# REST Sync Bridge for GCP e2-micro VM
@app.post("/api/sync_bridge/push_jobs")
async def push_jobs_from_gcp(request: Request, x_sync_token: Optional[str] = Header(None)):
    import hmac
    expected = sync_bridge_token or os.getenv("SYNC_BRIDGE_TOKEN", "")
    if not expected or not x_sync_token or not hmac.compare_digest(x_sync_token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized Sync Bridge Token")

    body = await request.json()
    jobs = body.get("jobs", [])
    res = sync_jobs_from_remote_payload(jobs)
    return JSONResponse(res)


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
