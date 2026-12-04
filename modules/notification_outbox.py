"""Durable, at-most-once attempts for newly verified vacancies.

Telegram has no idempotency key: an interrupted send remains uncertain and is
never blindly retried. Only explicit API success is labelled sent.
"""
import hashlib
import os
import sqlite3
from datetime import datetime, timezone


def connect(database):
    db = sqlite3.connect(database, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS notification_outbox (
        recipient TEXT NOT NULL, vacancy_key TEXT NOT NULL, job_id TEXT NOT NULL,
        status TEXT NOT NULL, created_at TEXT NOT NULL, sent_at TEXT,
        message_id TEXT, PRIMARY KEY(recipient, vacancy_key))''')
    db.commit()
    return db


def vacancy_key(job):
    from modules.ingest import clean_url, extract_canonical_requisition_id
    from modules.job_serialization import json_object
    evidence = json_object(job.get('evidence')).get('verification', {})
    url = evidence.get('application_url') or job.get('job_url', '')
    return extract_canonical_requisition_id('', clean_url(url), job.get('company', ''), job.get('title', ''))[0]


async def deliver_verified_alerts(enabled=True, database=None, sender=None):
    from db.database import DB_PATH
    from modules.dashboard_api import DashboardStore
    from pathlib import Path
    if not enabled or os.getenv('DRY_RUN', '').lower() == 'true':
        return {'status': 'disabled', 'sent': 0}
    if not os.getenv('TG_BOT_TOKEN') or not os.getenv('TG_CHAT_ID'):
        return {'status': 'not_configured', 'sent': 0}
    if sender is None:
        from modules.telegram_bot import send_telegram_message
        sender = send_telegram_message
    database = database or DB_PATH
    recipient = hashlib.sha256(os.environ['TG_CHAT_ID'].encode()).hexdigest()
    jobs = DashboardStore(Path(database)).jobs(scope='shortlist', sort='recent', page_size=5000)['items']
    sent = attempted = 0
    with connect(database) as db:
        # A crash during SENDING has an unknown delivery outcome, not a failed send.
        db.execute("UPDATE notification_outbox SET status='UNCERTAIN' WHERE status='SENDING' AND recipient=?", (recipient,))
        for job in jobs:
            db.execute('INSERT OR IGNORE INTO notification_outbox VALUES (?,?,?,?,?,?,?)',
                       (recipient, vacancy_key(job), job['job_id'], 'PENDING', datetime.now(timezone.utc).isoformat(), None, None))
        db.commit()
        for job in jobs:
            if attempted >= 3:
                break
            key = vacancy_key(job)
            claim = db.execute("UPDATE notification_outbox SET status='SENDING' WHERE recipient=? AND vacancy_key=? AND status='PENDING'", (recipient, key))
            db.commit()
            if not claim.rowcount:
                continue
            attempted += 1
            message = (f"New verified vacancy: {job['title']} at {job['company']}\n"
                       f"{job.get('location') or 'See posting'}\n{job['job_url']}\n"
                       f"Stage in your Chrome: /approve {job['job_id']}\nYou review and click final Submit.")
            try:
                result = await sender(message, parse_mode=None)
            except Exception:
                result = {'status': 'uncertain'}
            response = result.get('response') or {}
            confirmed = result.get('status') == 'sent' and isinstance(response, dict) and response.get('ok') is True
            status = 'SENT' if confirmed else 'UNCERTAIN'
            message_id = str(response.get('result', {}).get('message_id', '')) if confirmed else None
            db.execute('UPDATE notification_outbox SET status=?, sent_at=?, message_id=? WHERE recipient=? AND vacancy_key=?',
                       (status, datetime.now(timezone.utc).isoformat() if confirmed else None, message_id, recipient, key))
            db.commit()
            sent += int(confirmed)
    return {'status': 'complete', 'attempted': attempted, 'sent': sent, 'uncertain': attempted-sent}
