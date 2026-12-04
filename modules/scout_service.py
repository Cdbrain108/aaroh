"""One restartable owner for discovery, rechecks, export and publication."""
import asyncio
import contextlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = Path(os.getenv('AUTOAPPLY_RUNTIME_PATH', str(ROOT/'config/scout_runtime.json')))


@contextlib.asynccontextmanager
async def _async_timeout(delay):
    if hasattr(asyncio, "timeout"):
        async with asyncio.timeout(delay):
            yield
    else:
        try:
            import async_timeout
            async with async_timeout.timeout(delay):
                yield
        except ImportError:
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            if delay is None or delay <= 0:
                yield
                return
            h = loop.call_later(delay, task.cancel)
            try:
                yield
            except asyncio.CancelledError:
                raise TimeoutError("Work window elapsed.")
            finally:
                h.cancel()


def load_runtime():
    try: return json.loads(STATE_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError): return {}


def seconds_until_due(state=None, now=None):
    from modules.vacancy_contract import utc_time
    state = load_runtime() if state is None else state
    due = utc_time(state.get('next_run_at'))
    return max(0, (due-(now or datetime.now(timezone.utc))).total_seconds()) if due else 0


def save_runtime(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2, default=str), encoding='utf-8'); temporary.replace(STATE_PATH)


async def run_cycle(force=True):
    from modules.discovery_lock import discovery_lock
    with discovery_lock('scout-service') as acquired:
        if not acquired: return {'status': 'already_running'}
        if not force and seconds_until_due() > 0:
            return {'status': 'not_due', 'next_run_at': load_runtime().get('next_run_at')}
        return await _run_cycle(force_sources=force)


def ledger_versions():
    from db.database import SessionLocal, JobPosting
    with SessionLocal() as db:
        return {row.job_id: str(row.updated_at) for row in db.query(JobPosting.job_id, JobPosting.updated_at).all()}


async def collect_in_process(force):
    """Release scraper runtimes and their HTTP thread pools before dashboard export."""
    return await isolated_phase('--collect-to', ['--force-sources'] if force else [])


async def isolated_phase(option, flags=()):
    import sys
    import tempfile
    directory = STATE_PATH.parent
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        report = Path(temp) / 'sources.json'
        args = [sys.executable, str(ROOT/'scripts/continuous_scout.py'), option, str(report), *flags]
        process = await asyncio.create_subprocess_exec(*args)
        try:
            if await process.wait():
                raise RuntimeError(f'{option} subprocess exited with code {process.returncode}.')
            return json.loads(report.read_text(encoding='utf-8'))
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


async def _run_cycle(force_sources=False):
    import socket
    import uuid
    from db.database import init_db
    from modules.job_scout import run_live_scout_and_score
    from modules import dashboard_export
    from modules.discovery_settings import load_discovery_settings
    from modules.url_validator import recheck_due_jobs
    from modules.walkin_scout import init_walkin_table
    from modules import snapshot_publication
    init_db(); init_walkin_table()
    settings = load_discovery_settings()
    if not settings.enabled: return {'status': 'paused'}
    started = datetime.now(timezone.utc)
    prev = load_runtime()
    cycle_id = f"cycle_{started.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}"
    machine_id = socket.gethostname()
    worker_id = f"{machine_id}:{os.getpid()}"
    deadline_at = (started + timedelta(seconds=settings.work_window_seconds)).isoformat()
    state = {
        'status': 'running',
        'cycle_id': cycle_id,
        'machine_id': machine_id,
        'worker_id': worker_id,
        'current_stage': 'discovery_and_rechecks',
        'stage_deadline_at': deadline_at,
        'last_completed_cycle': prev.get('last_completed_cycle'),
        'last_published_at': prev.get('last_published_at'),
        'started_at': started.isoformat(),
        'work_window_seconds': settings.work_window_seconds,
    }
    save_runtime(state); before = ledger_versions()
    collector = collect_in_process if os.getenv('AUTOAPPLY_ISOLATE_DISCOVERY') == '1' else run_live_scout_and_score
    tasks = {'discovery': asyncio.create_task(collector(force=force_sources)),
             'rechecks': asyncio.create_task(recheck_due_jobs())}
    try:
        async with _async_timeout(settings.work_window_seconds):
            for name, task in tasks.items():
                try:
                    result = await task
                    if name == 'discovery': state.update(result)
                    else: state['rechecks'] = result
                except Exception as error:
                    state.update(status='partial', error=f'{name}: {type(error).__name__}')
    except (TimeoutError, asyncio.TimeoutError):
        state.update(status='partial', error='Work window elapsed. Completed source checks are saved; remaining work will resume.')
    finally:
        for task in tasks.values():
            if not task.done(): task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        recheck_task = tasks['rechecks']
        if 'rechecks' not in state and not recheck_task.cancelled() and recheck_task.exception() is None:
            state['rechecks'] = recheck_task.result()
    if state.get('status') == 'running': state['status'] = 'success'
    after = ledger_versions()
    state['new_records'] = len(after.keys()-before.keys())
    state['changed_records'] = sum(key in before and before[key] != version for key, version in after.items())
    state['completed_at'] = datetime.now(timezone.utc).isoformat()
    state['last_completed_cycle'] = {'cycle_id': cycle_id, 'status': state['status'], 'completed_at': state['completed_at']}
    state['next_run_at'] = (datetime.now(timezone.utc)+timedelta(seconds=settings.break_seconds)).isoformat()
    try:
        state['current_stage'] = 'export'
        save_runtime(state)
        pub_kwargs = {'enabled': settings.hosting_publish_enabled}
        if os.getenv('AUTOAPPLY_ISOLATE_DISCOVERY') == '1':
            projection = await isolated_phase('--export-to')
            state['verified_ready'] = projection['verified']
            pub_kwargs['firestore_result'] = projection['firestore']
        else:
            exported_rows, overview = await asyncio.to_thread(dashboard_export.sync_jobs)
            del exported_rows
            bundle = dashboard_export.get_last_bundle()
            if bundle is not None:
                pub_kwargs['bundle'] = bundle
            state['verified_ready'] = overview['verified']
        state['current_stage'] = 'notifications'
        from modules.notification_outbox import deliver_verified_alerts
        state['notifications'] = await deliver_verified_alerts(enabled=settings.telegram_alerts_enabled and os.getenv('AUTOAPPLY_DISABLE_ALERTS', '').lower() != 'true')
        state['snapshot_exported_at'] = datetime.now(timezone.utc).isoformat()
        state['delivery'] = 'Completed snapshot exported; cloud publication follows.'
        state['current_stage'] = 'publication'
        save_runtime(state)
        # The hosted bundle receives the final cycle status, counts and due time
        # before publication. Existing-record changes and news also publish.
        await asyncio.to_thread(dashboard_export.sync_runtime, state)
        state['publication'] = await snapshot_publication.publish_snapshot(**pub_kwargs)
        if state['publication'].get('status') == 'published':
            state['last_published_at'] = state['publication'].get('published_at') or datetime.now(timezone.utc).isoformat()
            state['build_id'] = state['publication'].get('build_id')
            state['delivery'] = 'Dashboard publication completed. See individual storage results.'
        else:
            state['delivery'] = 'Local snapshot exported; see publication status.'
        state['current_stage'] = 'idle'
    except Exception as error:
        state['export_error'] = type(error).__name__
        state['current_stage'] = 'error'
        if state['status'] == 'success': state['status'] = 'partial'
    save_runtime(state)
    try: await asyncio.to_thread(dashboard_export.sync_runtime, state)
    except Exception as error:
        state['export_error'] = type(error).__name__; save_runtime(state)
    return state


async def run_forever():
    from modules.discovery_settings import load_discovery_settings
    from modules.discovery_lock import discovery_lock
    from modules.worker_health import save_health
    with discovery_lock('continuous-worker') as acquired:
        if not acquired: return {'status': 'already_running'}
        async def heartbeat():
            while True:
                save_health(); await asyncio.sleep(30)
        pulse = asyncio.create_task(heartbeat()); save_health()
        try:
            while True:
                try:
                    settings = load_discovery_settings()
                    if settings.enabled and seconds_until_due() <= 0: await run_cycle(force=False)
                    delay = min(30, max(1, seconds_until_due())) if settings.enabled else 30
                except Exception as error:
                    now = datetime.now(timezone.utc)
                    save_runtime({'status': 'error', 'error': type(error).__name__, 'completed_at': now.isoformat(),
                                  'next_run_at': (now+timedelta(seconds=60)).isoformat()})
                    delay = 30
                await asyncio.sleep(delay)
        finally:
            pulse.cancel()
            with contextlib.suppress(asyncio.CancelledError): await pulse
            save_health('stopped')
