import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.factories import verified_job


def ready_record():
    from db.database import upsert_job
    key = 'integration-' + uuid4().hex[:12]
    job = verified_job(job_id=key, job_url='https://example.com/jobs/'+key)
    upsert_job(job)
    return job


def test_approval_binds_and_detects_changed_resume_or_content(monkeypatch):
    from db.database import enqueue_application_session
    from modules.application_approval import approval_matches
    job = ready_record()
    session = enqueue_application_session(job['job_id'])
    assert approval_matches(session, job)
    assert not approval_matches(session, {**job, 'description':'Changed requirements'})
    assert not approval_matches({**session, 'approved_resume_sha256':'different'}, job)


def test_claim_rechecks_expired_approval():
    from db.database import enqueue_application_session, claim_next_application_session, SessionLocal, ApplicationSession
    job = ready_record()
    session = enqueue_application_session(job['job_id'])
    with SessionLocal() as db:
        db.query(ApplicationSession).filter_by(session_id=session['session_id']).update({'approved_content_hash':'outdated'})
        db.commit()
    assert claim_next_application_session('fixture-pc', job_id=job['job_id']) is None
    with SessionLocal() as db:
        assert db.query(ApplicationSession).filter_by(session_id=session['session_id']).one().status == 'NEEDS_REAPPROVAL'


def test_worker_lease_cannot_be_reclaimed_or_updated_by_old_worker():
    from db.database import enqueue_application_session, claim_next_application_session, update_application_session_status, SessionLocal, ApplicationSession
    job = ready_record()
    session = enqueue_application_session(job['job_id'])
    first = claim_next_application_session('pc-one', job_id=job['job_id'])
    assert first
    assert claim_next_application_session('pc-two', job_id=job['job_id']) is None
    with SessionLocal() as db:
        db.query(ApplicationSession).filter_by(session_id=session['session_id']).update({'lease_expires_at':datetime.utcnow()-timedelta(seconds=1)})
        db.commit()
    assert claim_next_application_session('pc-two', job_id=job['job_id'])
    with pytest.raises(ValueError, match='lease'):
        update_application_session_status(session['session_id'], 'STAGED', worker_id='pc-one')
    assert update_application_session_status(session['session_id'], 'STAGED', worker_id='pc-two')['status'] == 'STAGED'


def test_worker_disconnect_cancels_browser_activity():
    from scripts.remote_worker import supervise
    cancelled = []
    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)
    async def relay():
        await asyncio.sleep(0)
        raise ConnectionError('offline')
    async def scenario():
        with pytest.raises(ConnectionError):
            await supervise(work, relay)
    asyncio.run(scenario())
    assert cancelled == [True]


def test_unknown_worker_result_does_not_claim_staged(monkeypatch):
    import local_worker
    from db.database import enqueue_application_session, claim_next_application_session, SessionLocal, ApplicationSession
    job = ready_record()
    enqueue_application_session(job['job_id'])
    session = claim_next_application_session('unknown-result-pc', job_id=job['job_id'])
    monkeypatch.setattr(local_worker, 'check_cdp_alive', lambda _: True)
    monkeypatch.setattr(local_worker, 'apply_to_job', AsyncMock(return_value={'status':'success'}))
    asyncio.run(local_worker.process_session(session, 'unknown-result-pc'))
    with SessionLocal() as db:
        assert db.query(ApplicationSession).filter_by(session_id=session['session_id']).one().status == 'NEEDS_INPUT'


def test_remote_auth_and_cors(monkeypatch):
    from modules.workspace_auth import install_workspace_auth
    monkeypatch.setenv('AUTOAPPLY_ACCESS_TOKEN', 'fixture-token')
    app = FastAPI()
    @app.get('/api/profile')
    def profile(): return {'private': True}
    @app.post('/api/action')
    def action(): return {'ok': True}
    install_workspace_auth(app)
    with TestClient(app) as client:
        assert client.get('/api/profile').status_code == 401
        assert client.get('/api/profile',headers={'Authorization':'Bearer wrong'}).status_code == 401
        headers={'Authorization':'Bearer fixture-token','Origin':'https://autoapply-jobs.web.app'}
        response=client.post('/api/action',headers=headers)
        assert response.status_code == 200
        assert response.headers['access-control-allow-origin'] == headers['Origin']
        assert response.headers['cache-control'] == 'no-store'
        assert client.post('/api/action',headers={**headers,'Origin':'https://untrusted.example'}).status_code == 403
        response=client.options('/api/action',headers={'Origin':headers['Origin'],'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'authorization,content-type'})
        assert response.status_code == 200


def test_two_cycles_restart_due_time_and_final_snapshot(monkeypatch, tmp_path):
    import modules.scout_service as service
    import modules.dashboard_export as export
    import modules.job_scout as scout
    from modules.discovery_settings import DiscoverySettings
    monkeypatch.setattr(service,'STATE_PATH',tmp_path/'runtime.json')
    monkeypatch.setattr('modules.discovery_settings.load_discovery_settings',lambda:DiscoverySettings())
    run=AsyncMock(return_value={'status':'success','total_scraped':0})
    monkeypatch.setattr(scout,'run_live_scout_and_score',run)
    monkeypatch.setattr(export,'sync_jobs',lambda:([],{'verified':0}))
    snapshots=[]
    monkeypatch.setattr(export,'sync_runtime',lambda state:snapshots.append(dict(state)))
    async def scenario():
        first=await service.run_cycle()
        assert first['completed_at'] and first['next_run_at']
        assert first['notifications']['status']=='disabled'
        assert (await service.run_cycle(force=False))['status']=='not_due'
        service.save_runtime({**first,'next_run_at':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()})
        second=await service.run_cycle(force=False)
        assert second['status']=='success'
    asyncio.run(scenario())
    assert run.await_count==2
    assert snapshots[-1]==service.load_runtime()
    assert snapshots[-1]['status']!='running'


def test_overlapping_cycle_does_not_overwrite_runtime(monkeypatch,tmp_path):
    import modules.scout_service as service
    monkeypatch.setattr(service,'STATE_PATH',tmp_path/'runtime.json')
    async def scenario():
        entered=asyncio.Event(); release=asyncio.Event()
        async def cycle(force_sources=False):
            service.save_runtime({'status':'running','owner':'first'})
            entered.set(); await release.wait(); return {'status':'success'}
        monkeypatch.setattr(service,'_run_cycle',cycle)
        first=asyncio.create_task(service.run_cycle());await entered.wait()
        assert (await service.run_cycle())['status']=='already_running'
        assert service.load_runtime()['owner']=='first'
        release.set(); await first
    asyncio.run(scenario())


def test_notification_cap_dedupe_restart_and_uncertain_delivery(monkeypatch,tmp_path):
    from modules.notification_outbox import deliver_verified_alerts, connect
    monkeypatch.setenv('DRY_RUN','false');monkeypatch.setenv('TG_BOT_TOKEN','fixture');monkeypatch.setenv('TG_CHAT_ID','fixture-chat')
    jobs=[verified_job(job_id=str(i),job_url=f'https://example.com/jobs/{i}') for i in range(5)]
    monkeypatch.setattr('modules.dashboard_api.DashboardStore.jobs',lambda *a,**k:{'items':jobs})
    sent=[]
    async def sender(message,**kwargs):
        sent.append(message)
        if len(sent)==2: raise TimeoutError('delivery unknown')
        return {'status':'sent','response':{'ok':True,'result':{'message_id':len(sent)}}}
    async def scenario():
        first=await deliver_verified_alerts(database=tmp_path/'outbox.sqlite',sender=sender)
        assert first=={'status':'complete','attempted':3,'sent':2,'uncertain':1}
        assert (await deliver_verified_alerts(database=tmp_path/'outbox.sqlite',sender=sender))['sent']==2
        assert (await deliver_verified_alerts(database=tmp_path/'outbox.sqlite',sender=sender))['attempted']==0
    asyncio.run(scenario())
    assert len(sent)==5
    with connect(tmp_path/'outbox.sqlite') as db:
        assert db.execute("SELECT count(*) FROM notification_outbox WHERE status='UNCERTAIN'").fetchone()[0]==1


def test_apply_link_without_working_form_is_not_open():
    from modules.url_validator import check_url_health
    job=verified_job()
    html=f"<h1>{job['title']}</h1><main>{job['company']} {job['description']}</main><a href='/apply/role'>Apply now</a>"
    async def scenario():
        for status,body,expected in [(404,'Gone','UNKNOWN'),(200,'<input type=email name=email><input type=file name=resume>','OPEN'),(200,'<input type=email><input type=password>','UNKNOWN')]:
            def transport(request):
                return httpx.Response(200,text=html) if '/jobs/' in request.url.path else httpx.Response(status,text=body)
            async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
                result=await check_url_health(job['job_url'],job['title'],client=client,expected_company=job['company'])
                assert result['availability_state']==expected
    asyncio.run(scenario())


def test_no_receipt_from_instructions_old_text_or_another_host():
    from modules.staging_checks import observed_receipt
    url='https://example.com/apply/role'
    assert observed_receipt('Thank you for applying!','',False,url,url)
    assert not observed_receipt('Thank you for applying!','Thank you for applying!',False,url,url)
    assert not observed_receipt('Thank you for applying!','',True,url,url)
    assert not observed_receipt('Thank you for applying!','',False,'https://other.example/receipt',url)
    assert not observed_receipt('After you submit, your application received notice appears.','',False,url,url)


def test_field_checks_and_submit_control_boundary():
    from modules.staging_checks import verify_field, may_click
    class Field:
        async def input_value(self): return 'wrong'
        async def evaluate(self, script): return {'tag':'button','type':'submit','text':'Next','href':''}
    async def scenario():
        assert not await verify_field(Field(),'fill','intended')
        assert not await may_click(Field())
    asyncio.run(scenario())


def test_linkedin_slug_urls_share_canonical_identity():
    from modules.ingest import extract_canonical_requisition_id
    a=extract_canonical_requisition_id('','https://linkedin.com/jobs/view/1234567890','Company','AI Engineer')
    b=extract_canonical_requisition_id('','https://in.linkedin.com/jobs/view/ai-engineer-company-1234567890','Company','AI Engineer')
    assert a==b


def test_snapshot_excludes_private_profile_and_application_events(tmp_path,monkeypatch):
    from modules.dashboard_export import sync_jobs
    from db.database import DB_PATH
    monkeypatch.setattr('modules.dashboard_export.discovery_projection',lambda:{'sources':[],'contacts':[],'updates':[]})
    sync_jobs(database=DB_PATH,output_dir=tmp_path)
    assert json.loads((tmp_path/'candidate_profile.json').read_text())=={'requires_connection':True}
    assert json.loads((tmp_path/'sessions.json').read_text())=={'items':[],'requires_connection':True}
    jobs=json.loads((tmp_path/'jobs.json').read_text())['items']
    assert all('tailored_pitch' not in job and 'application_status' not in job for job in jobs)


def test_cloud_approval_uses_recorded_resume_hash_but_pc_requires_file(monkeypatch):
    import modules.application_approval as approval
    monkeypatch.setattr(approval,'load_candidate_profile',lambda:{'documents':{'resume_path':'/pc/resume.pdf','resume_sha256':'a'*64},'core_skills':['Python']})
    def unavailable(**kwargs): raise ValueError('PC file unavailable here')
    monkeypatch.setattr(approval,'resume_metadata',unavailable)
    job=verified_job();session=approval.approval_snapshot(job)
    assert approval.approval_matches(session,job)
    assert not approval.approval_matches(session,job,require_local_resume=True)


def test_legacy_profile_update_merges_instead_of_erasing(tmp_path,monkeypatch):
    import modules.candidate as candidate
    from main import app
    path=tmp_path/'profile.json';path.write_text(json.dumps({'education':{'degree':'B.Tech'},'core_skills':['Python'],'career_preferences':{'years_of_experience':0}}))
    monkeypatch.setattr(candidate,'PROFILE_PATH',path)
    monkeypatch.delenv('AUTOAPPLY_ACCESS_TOKEN',raising=False)
    with TestClient(app) as client:
        assert client.post('/api/candidate_profile',json={'core_skills':['Python','SQL']}).status_code==200
    assert json.loads(path.read_text())['education']['degree']=='B.Tech'


def test_known_small_experience_does_not_match_ten_year_option():
    from modules.staging_checks import experience_option
    options=[{'text':'10 years','value':'10'},{'text':'0-1 years','value':'junior'}]
    assert experience_option(options,0.5)=='junior'
    assert experience_option(options,None) is None


def test_deduplication_preserves_submission_decision():
    from modules.vacancy_identity import unique_vacancies
    jobs=[verified_job(job_id='first',job_url='https://linkedin.com/jobs/view/1234567890'),
          verified_job(job_id='second',job_url='https://in.linkedin.com/jobs/view/junior-1234567890',status='APPLIED_SUCCESSFULLY')]
    result=unique_vacancies(jobs)
    assert len(result)==1
    assert result[0]['status']=='APPLIED_SUCCESSFULLY'
    assert result[0]['source_copy_count']==2


def test_dashboard_worker_ownership_and_pause_resume_controls():
    from modules.dashboard_api import create_dashboard_router
    from db.database import enqueue_application_session,claim_next_application_session
    job=ready_record();enqueue_application_session(job['job_id'])
    session=claim_next_application_session('route-pc',job_id=job['job_id']);sid=session['session_id']
    app=FastAPI();app.include_router(create_dashboard_router())
    with TestClient(app) as client:
        path='/api/dashboard/worker/sessions/'+sid
        assert client.post(path,json={'worker_id':'other-pc','status':'STAGED'}).status_code==409
        assert client.post(path,json={'worker_id':'route-pc','status':'IN_PROGRESS'}).status_code==200
        assert client.post('/api/dashboard/sessions/'+sid+'/pause').json()['status']=='PAUSE_REQUESTED'
        current=client.post(path,json={'worker_id':'route-pc','status':'NEEDS_INPUT'}).json()
        assert current['control_action'].startswith('PAUSE:')
        assert client.post('/api/dashboard/sessions/'+sid+'/resume').json()['status']=='RESUME_REQUESTED'
        current=client.post(path,json={'worker_id':'route-pc','status':'NEEDS_INPUT'}).json()
        assert current['control_action'].startswith('RESUME:')
        ack=client.post(path,json={'worker_id':'route-pc','status':'IN_PROGRESS','control_ack':current['control_action']}).json()
        assert ack['control_action'] is None
        assert client.post('/api/dashboard/sessions/'+sid+'/cancel').status_code==200
        assert client.post(path,json={'worker_id':'route-pc','status':'IN_PROGRESS'}).json()['status']=='CANCELLED'
