"""Commands from the configured candidate chat; durable dedupe across restarts."""
import asyncio
import json
import os
from pathlib import Path


async def handle_command(command):
    from db.database import DB_PATH, enqueue_application_session, get_queued_application_sessions, cancel_application_session
    from modules.dashboard_api import DashboardStore
    store = DashboardStore(Path(DB_PATH))
    parts = command.split()
    if not parts:
        return None
    name = parts[0].split('@')[0]
    if name in {'/start','/help'}:
        return 'Aaroh: /status, /pending, /approve <job_id>, /sessions, /cancel <session_id>, /run_now. Approval stages a form in your Chrome. You click final Submit.'
    if name == '/status':
        summary = store.overview()
        return f"Verified vacancies: {summary['verified']}. Needs review: {summary['needs_review']}. See Activity for source failures and the next cycle."
    if name == '/pending':
        jobs = store.jobs(scope='shortlist', page_size=3)['items']
        return '\n\n'.join(f"{j['title']} at {j['company']}\n{j['job_url']}\n/approve {j['job_id']}" for j in jobs) or 'No currently verified vacancies.'
    if name == '/approve' and len(parts) == 2:
        try:
            session = enqueue_application_session(parts[1])
            return f"Staging session {session['session_id']}: {session['status']}. Your PC worker must be online. You click final Submit."
        except ValueError as error:
            return str(error)
    if name in {'/sessions','/queue'}:
        sessions = get_queued_application_sessions()
        return '\n'.join(f"{s['session_id']}: {s['status']}" for s in sessions[:10]) or 'No active application sessions.'
    if name == '/cancel' and len(parts) == 2:
        try:
            result = cancel_application_session(parts[1])
            return f"{result['session_id']}: {result['status']}"
        except ValueError as error:
            return str(error)
    if name == '/run_now':
        from modules.scout_service import run_cycle
        result = await run_cycle()
        return f"Discovery: {result['status']}. New records: {result.get('new_records',0)}; verified: {result.get('verified_ready',0)}."
    return 'Use /help for supported commands.'


async def poll_once():
    if os.getenv('DRY_RUN','').lower() == 'true':
        return
    from modules.telegram_bot import get_telegram_creds, send_telegram_message
    from modules.discovery_lock import discovery_lock
    from db.database import DB_PATH
    import httpx
    token, chat = get_telegram_creds()
    if not token or not chat:
        return
    with discovery_lock('telegram-listener') as acquired:
        if not acquired:
            return
        path = Path(DB_PATH).parent / 'telegram_cursor.json'
        try:
            cursor = int(json.loads(path.read_text())['update_id'])
        except (OSError, ValueError, KeyError):
            cursor = -1
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f'https://api.telegram.org/bot{token}/getUpdates', params={'offset':cursor+1,'timeout':4})
            response.raise_for_status()
            for update in response.json().get('result', []):
                uid = update.get('update_id', -1)
                if uid <= cursor:
                    continue
                # Claim before action: crash recovery never replays approvals or sends.
                temp = path.with_suffix('.tmp')
                temp.write_text(json.dumps({'update_id':uid}))
                temp.replace(path)
                cursor = uid
                message = update.get('message', {})
                if str(message.get('chat', {}).get('id', '')) != chat:
                    continue
                reply = await handle_command(message.get('text','').strip())
                if reply:
                    await send_telegram_message(reply, parse_mode=None)
