"""Authenticated cloud queue -> local visible Chrome. No applications on the VM.

Set AUTOAPPLY_SERVER_URL and AUTOAPPLY_ACCESS_TOKEN, then run this on the PC.
The local database is a worker cache; the server owns approval and outcome state.
"""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import socket
import sys
import uuid
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def supervise(process, relay):
    """Stop browser automation immediately if the authoritative relay fails."""
    work = asyncio.create_task(process())
    heartbeat = asyncio.create_task(relay())
    try:
        done, _ = await asyncio.wait({work, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if heartbeat in done:
            await heartbeat
            raise ConnectionError('Application relay stopped.')
        return await work
    finally:
        for task in (work, heartbeat):
            task.cancel()
        await asyncio.gather(work, heartbeat, return_exceptions=True)


async def run():
    import httpx
    from db.database import init_db, upsert_job, SessionLocal, ApplicationSession
    from local_worker import process_session
    url=os.environ['AUTOAPPLY_SERVER_URL'].rstrip('/')
    token=os.environ['AUTOAPPLY_ACCESS_TOKEN']
    if not url.startswith('https://') and not url.startswith(('http://127.0.0.1:', 'http://localhost:')):
        raise ValueError('Use HTTPS for a remote worker connection.')
    worker='pc-'+socket.gethostname()+'-'+uuid.uuid4().hex[:8]
    init_db()
    async with httpx.AsyncClient(base_url=url,headers={'Authorization':'Bearer '+token},timeout=20) as client:
        received_controls={}
        async def report(sid):
            with SessionLocal() as db:
                current=db.query(ApplicationSession).filter_by(session_id=sid).one()
                events=json.loads(current.event_log or '[]')
                evidence=(events[-1].get('details') or {}) if events else {}
                status=current.status
                control_ack=received_controls.get(sid) if not current.control_action else None
            if status=='CLAIMED':
                status='IN_PROGRESS'
            response=await client.post('/api/dashboard/worker/sessions/'+sid,
                json={'worker_id':worker,'status':status,'evidence':evidence,'control_ack':control_ack})
            response.raise_for_status()
            payload=response.json()
            if payload.get('control_action') and payload['control_action']!=received_controls.get(sid):
                received_controls[sid]=payload['control_action']
                with SessionLocal() as db:
                    db.query(ApplicationSession).filter_by(session_id=sid).update({'control_action':payload['control_action']});db.commit()
            if payload.get('status')=='CANCELLED':
                with SessionLocal() as db:
                    db.query(ApplicationSession).filter_by(session_id=sid).update({'status':'CANCELLED'});db.commit()
                raise ConnectionError('Application cancelled by the candidate.')
        while True:
            try:
                response=await client.post('/api/dashboard/worker/claim',json={'worker_id':worker})
                response.raise_for_status(); payload=response.json(); session=payload.get('session')
                if not session:
                    await asyncio.sleep(15);continue
                job=payload['job']
                # Parse date columns at the cache boundary; preserve all server evidence.
                for key in ['posted_at','availability_checked_at','availability_expires_at','description_fetched_at']:
                    if job.get(key): job[key]=datetime.fromisoformat(job[key].replace('Z','+00:00'))
                upsert_job(job)
                with SessionLocal() as db:
                    row=db.query(ApplicationSession).filter_by(session_id=session['session_id']).first()
                    if not row: row=ApplicationSession(session_id=session['session_id'],job_id=session['job_id']);db.add(row)
                    for key in ['approved_profile_hash','approved_content_hash','approved_resume_sha256','approved_url','approved_by']:
                        setattr(row,key,session.get(key))
                    row.lease_expires_at = datetime.fromisoformat(session['lease_expires_at'])
                    row.status='CLAIMED';row.worker_id=worker;row.event_log='[]';db.commit()
                async def relay():
                    while True:
                        await report(session['session_id']);await asyncio.sleep(20)
                async def process():
                    return await process_session(session,worker,os.getenv('AUTOAPPLY_CDP_URL','http://127.0.0.1:9222'))
                await supervise(process, relay)
                await report(session['session_id'])
            except (httpx.HTTPError, OSError) as error:
                print(f'Worker connection unavailable: {type(error).__name__}. Retrying in 30 seconds.')
                await asyncio.sleep(30)


if __name__=='__main__':
    os.environ.setdefault('AUTOAPPLY_DB_PATH',str(ROOT/'db/worker_cache.sqlite'))
    asyncio.run(run())
