"""Run the career workspace and discovery scheduler without messaging integrations.

    python -m uvicorn scripts.workspace_server:app --host 127.0.0.1 --port 8086
"""
import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from modules.candidate import load_candidate_profile, merge_profile
from modules.dashboard_api import DashboardStore, create_dashboard_router

ROOT = Path(__file__).resolve().parents[1]


async def discovery_loop():
    from modules.scout_service import run_forever
    await run_forever()


@asynccontextmanager
async def lifespan(app):
    from db.database import init_db
    init_db()
    from modules.walkin_scout import init_walkin_table
    init_walkin_table()
    task = asyncio.create_task(discovery_loop()) if os.getenv('DISABLE_SCHEDULER','false').lower() != 'true' else None
    yield
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError): await task


app = FastAPI(title='Aaroh career workspace', lifespan=lifespan)
from modules.workspace_auth import install_workspace_auth
install_workspace_auth(app)

app.mount('/static', StaticFiles(directory=ROOT/'static'), name='static')
app.include_router(create_dashboard_router(
    DashboardStore(Path(os.getenv('AUTOAPPLY_DB_PATH',str(ROOT/'db/jobs_ledger.sqlite'))), ROOT/'config/candidate_profile.json'),
    personal_prefill=os.name == 'nt'))


@app.get('/')
def index():
    return FileResponse(ROOT/'templates/index.html',headers={'Cache-Control':'no-cache'})


@app.get('/api/candidate_profile')
def profile():
    return load_candidate_profile()


@app.post('/api/candidate_profile')
def update_profile(patch: dict):
    try: return merge_profile(patch)
    except ValueError as error: raise HTTPException(400,str(error))
