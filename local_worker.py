#!/usr/bin/env python3
"""Local Chrome worker for assisted staging and verified automatic Lever applications."""

import sys
import os
import time
import socket
import argparse
import asyncio
import json
import urllib.request
from datetime import datetime, timezone

# Ensure project root is on sys.path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from db.database import (
    claim_next_application_session,
    update_application_session_status,
    get_job_by_id,
    enqueue_application_session,
    SessionLocal,
    JobPosting,
    ApplicationSession,
)
from modules.live_dom_applier import apply_to_job, verify_candidate_resume


def check_cdp_alive(cdp_url: str = "http://127.0.0.1:9222") -> bool:
    """Checks if Google Chrome is listening with remote debugging on CDP."""
    try:
        url = f"{cdp_url.rstrip('/')}/json/version"
        req = urllib.request.Request(url, headers={"User-Agent": "AutoApply-LocalWorker"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


async def notify_telegram(message: str):
    """Sends asynchronous notification to candidate via Telegram bot if configured."""
    try:
        from modules.telegram_bot import send_telegram_message
        await send_telegram_message(message)
    except Exception as e:
        print(f"[Worker] Telegram notification note: {e}")


async def process_session(sess: dict, worker_id: str, cdp_url: str = "http://127.0.0.1:9222", *, connected_browser=None) -> bool:
    from modules.discovery_lock import discovery_lock
    with discovery_lock('chrome-staging') as acquired:
        if not acquired:
            update_application_session_status(sess['session_id'], 'NEEDS_INPUT', {'reason':'Another task owns your Chrome session.'})
            return False
        return await _process_session(sess, worker_id, cdp_url, connected_browser)


async def _process_session(sess: dict, worker_id: str, cdp_url: str, connected_browser=None) -> bool:
    from modules.vacancy_contract import readiness
    from db.database import heartbeat_application_session
    sid, jid = sess['session_id'], sess['job_id']
    job = get_job_by_id(jid)
    from modules.application_approval import approval_matches
    if not job or not readiness(job)['shortlist_ready'] or not approval_matches(sess, job, require_local_resume=True):
        update_application_session_status(sid, 'NEEDS_REAPPROVAL', {'reason':'Vacancy evidence changed or expired; recheck before staging.'})
        return False
    valid, resume_path, message = verify_candidate_resume()
    if not valid:
        update_application_session_status(sid, 'NEEDS_INPUT', {'reason':message})
        return False
    if connected_browser is None and not check_cdp_alive(cdp_url):
        update_application_session_status(sid, 'NEEDS_LOGIN', {'reason':'Open your configured Chrome session with remote debugging, then resume.'})
        return False
    async def heartbeat():
        while True:
            heartbeat_application_session(sid,worker_id)
            await asyncio.sleep(30)
    beat = asyncio.create_task(heartbeat())
    try:
        update_application_session_status(sid,'IN_PROGRESS',{'worker':worker_id})
        result = await apply_to_job(jid,headless=False,allow_submit=False,cdp_url=cdp_url,session_id=sid,
                                    connected_browser=connected_browser)
        if result.get('status')=='submitted' and result.get('receipt_text') and result.get('receipt_url'):
            update_application_session_status(sid,'CONFIRMED_SUBMITTED',{
                'confirmation_source':'employer_page','receipt_text':result['receipt_text'],
                'receipt_url':result['receipt_url'],'receipt_id':result.get('receipt_id')})
            return True
        status = {'staged':'STAGED', 'needs_login':'NEEDS_LOGIN', 'needs_reapproval':'NEEDS_REAPPROVAL',
                  'cancelled':'CANCELLED', 'failed':'FAILED'}.get(result.get('status'), 'NEEDS_INPUT')
        update_application_session_status(sid,status,{'reason':result.get('error') or result.get('message') or 'Waiting for manual review; no submission confirmation observed.'})
        return False
    except Exception as error:
        update_application_session_status(sid,'NEEDS_INPUT',{'reason':str(error)})
        return False
    finally:
        beat.cancel()
        import contextlib
        with contextlib.suppress(asyncio.CancelledError):
            await beat


async def run_personal_worker(args, worker_id):
    from playwright.async_api import Error, async_playwright
    from modules.lever_application import run_next, submission_enabled
    from modules.personal_chrome import personal_endpoint
    if args.auto_apply and not submission_enabled():
        print(await run_next(worker_id, None, args.job_id), flush=True)
        return
    async with async_playwright() as pw:
        browser = None
        waiting = False
        while True:
            if browser is None or not browser.is_connected():
                endpoint = personal_endpoint()
                if not endpoint:
                    if not waiting:
                        print('Waiting for personal Chrome. Enable remote debugging in chrome://inspect/#remote-debugging.', flush=True)
                    if args.once or args.job_id:
                        return
                    waiting = True
                    await asyncio.sleep(5)
                    continue
                print('Choose Allow when your personal Chrome asks to connect.', flush=True)
                try:
                    # Initial setup can wait while the candidate reads Chrome's consent prompt.
                    browser = await pw.chromium.connect_over_cdp(endpoint, timeout=0, no_defaults=True)
                except Error as error:
                    import re
                    # Chrome's endpoint contains a session identifier. Keep it out of the terminal.
                    reason = re.sub(r'(?:wss?|https?)://\S+', '[local browser]', str(error).split('Call log:')[0])
                    raise SystemExit(f'Could not connect to personal Chrome: {reason.strip()}')
                if not browser.contexts:
                    raise SystemExit('Open a regular window in your personal Chrome and restart the worker.')
                waiting = False
                print('Connected to personal Chrome.', flush=True)
                if args.show_dashboard:
                    args.show_dashboard = False
                    try:
                        tab = await browser.contexts[0].new_page()
                        await tab.goto('http://127.0.0.1:8086/', wait_until='commit')
                        await tab.bring_to_front()
                        print('Opened Aaroh in a new personal Chrome tab.', flush=True)
                    except Error:
                        print('The dashboard could not open. The application worker will continue.', flush=True)
            try:
                if args.auto_apply:
                    result = await run_next(worker_id, None, args.job_id, connected_browser=browser)
                    print(result, flush=True)
                else:
                    if args.job_id:
                        enqueue_application_session(args.job_id)
                    claimed = claim_next_application_session(worker_id, job_id=args.job_id)
                    if claimed:
                        await process_session(claimed, worker_id, None, connected_browser=browser)
            except Exception as error:
                if args.once or args.job_id:
                    raise
                print(f'Application worker paused this attempt ({type(error).__name__}).', flush=True)
            if args.once or args.job_id:
                return
            await asyncio.sleep(max(1, args.interval))


def main():
    parser = argparse.ArgumentParser(description="AutoApply-MCP Local PC Worker")
    parser.add_argument("--poll", action="store_true", default=True, help="Poll queue continuously (default: True)")
    parser.add_argument("--once", action="store_true", help="Process at most one session then exit")
    parser.add_argument("--job-id", type=str, default=None, help="Enqueue and stage a specific job ID immediately")
    parser.add_argument("--interval", type=int, default=5, help="Seconds to sleep when queue is empty (default: 5)")
    parser.add_argument("--cdp-url", help="Use an explicitly selected Chrome endpoint instead of personal Chrome.")
    parser.add_argument("--show-dashboard", action="store_true", help="Open the dashboard in personal Chrome after connecting.")
    parser.add_argument("--worker-id", type=str, default=None, help="Custom worker ID")
    parser.add_argument("--auto-apply", action="store_true", help="Process verified standard Lever forms matching your saved preferences. DRY_RUN=false enables submission.")
    args = parser.parse_args()

    hostname = socket.gethostname()
    worker_id = args.worker_id or f"worker_pc_{hostname}_{os.getpid()}"
    from db.database import init_db
    init_db()
    if not args.cdp_url and os.name != 'nt':
        args.cdp_url = 'http://127.0.0.1:9222'
    if not args.cdp_url:
        from contextlib import nullcontext
        from modules.discovery_lock import discovery_lock
        mode = 'automatic' if args.auto_apply else 'assisted'
        lock = nullcontext(True) if args.once or args.job_id else discovery_lock('personal-chrome-' + mode)
        with lock as owner:
            if not owner:
                print(f'A personal Chrome {mode} worker is already running.', flush=True)
                return
            asyncio.run(run_personal_worker(args, worker_id))
        return
    if args.auto_apply:
        from modules.lever_application import run_next, submission_enabled
        while True:
            try:
                print(asyncio.run(run_next(worker_id, args.cdp_url, args.job_id)), flush=True)
            except Exception as error:
                print(f'Automatic worker: {type(error).__name__}: {error}', flush=True)
                if args.once or args.job_id:
                    raise
            if args.once or args.job_id or not submission_enabled():
                return
            time.sleep(max(1, args.interval))

    print("=" * 70)
    print("🤖 AutoApply-MCP Local PC Worker")
    print("   Candidate: Anuj Kesharwani (B.Tech AI 2024)")
    print(f"   Worker ID: {worker_id}")
    print(f"   CDP URL:   {args.cdp_url}")
    print(f"   Mode:      {'Single Job' if args.job_id else ('Once' if args.once else 'Continuous Polling')}")
    print("=" * 70)

    # Check initial CDP availability
    if check_cdp_alive(args.cdp_url):
        print(f"✅ Chrome CDP detected on {args.cdp_url}. Ready to attach to active browser tabs.")
    else:
        print(f"ℹ️  Chrome CDP not detected on {args.cdp_url}.")
        print("   (To connect to your existing Chrome, run Launch_Chrome_Debug.bat)")
        print("   (The worker pauses until your configured Chrome session is available.)")

    # Single job mode
    if args.job_id:
        print(f"[Worker] Enqueuing target job: {args.job_id}...")
        sess = enqueue_application_session(args.job_id)
        claimed = claim_next_application_session(worker_id=worker_id, job_id=args.job_id)
        if claimed:
            asyncio.run(process_session(claimed, worker_id, args.cdp_url))
        else:
            print("[Worker] Failed to claim session for target job.")
        return

    # Polling loop
    print(f"\n[Worker] Polling for queued applications (every {args.interval}s)... Press Ctrl+C to stop.\n")
    idle_count = 0

    try:
        while True:
            claimed = claim_next_application_session(worker_id=worker_id)
            if claimed:
                idle_count = 0
                asyncio.run(process_session(claimed, worker_id, args.cdp_url))
                if args.once:
                    print("[Worker] Completed --once run. Exiting.")
                    break
            else:
                if args.once:
                    return
                idle_count += 1
                if idle_count % 12 == 1:
                    now_str = datetime.now().strftime("%H:%M:%S")
                    print(f"[{now_str}] 💤 Queue empty. Waiting for /approve commands from Telegram or UI...")
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[Worker] Shutting down gracefully on candidate signal. Goodbye!")


if __name__ == "__main__":
    main()
