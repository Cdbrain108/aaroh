"""Source-backed hiring events. No seeds or guessed schedules."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from modules.job_serialization import json_object, string_list
from modules.opportunity_policy import AI_DOMAIN, assess_opportunity
from modules.web_safety import public_job_url
from modules.vacancy_contract import utc_time

DB_PATH = os.getenv('AUTOAPPLY_DB_PATH', str(Path(__file__).resolve().parents[1]/'db/jobs_ledger.sqlite'))
SEED_WALKIN_DRIVES = []
EXTRA_COLUMNS = {'starts_at': 'TEXT', 'ends_at': 'TEXT', 'event_timezone': 'TEXT',
                 'checked_at': 'TEXT', 'expires_at': 'TEXT', 'evidence': 'TEXT', 'eligibility_status': 'TEXT'}


def init_walkin_table(db_path=DB_PATH):
    with sqlite3.connect(db_path, timeout=20) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS walkin_drives (
            id INTEGER PRIMARY KEY AUTOINCREMENT, drive_id TEXT UNIQUE NOT NULL,
            company TEXT NOT NULL, role_title TEXT NOT NULL, experience_required TEXT,
            eligible_batches TEXT, drive_dates TEXT NOT NULL, reporting_time TEXT NOT NULL,
            venue_address TEXT NOT NULL, landmark TEXT, city TEXT NOT NULL, maps_url TEXT,
            skills_required TEXT DEFAULT '[]', documents_required TEXT DEFAULT '[]',
            salary_or_stipend TEXT, registration_url TEXT, source_platform TEXT, source_url TEXT,
            verified_status TEXT DEFAULT 'NEEDS_REVIEW', notes TEXT, created_at TEXT, updated_at TEXT)''')
        columns = {row[1] for row in db.execute('PRAGMA table_info(walkin_drives)')}
        for name, kind in EXTRA_COLUMNS.items():
            if name not in columns: db.execute(f'ALTER TABLE walkin_drives ADD COLUMN {name} {kind}')
        db.execute("""UPDATE walkin_drives
            SET verified_status='RETIRED_SEED', notes='Retired synthetic record; no current source evidence.'
            WHERE drive_id LIKE 'walkin_%'
               OR drive_id LIKE 'event_%_2024_%'
               OR notes LIKE '%Retired synthetic record%'
               OR (starts_at IS NULL AND (evidence IS NULL OR evidence = '' OR evidence = '{}'))""")


def seed_walkin_drives(db_path=DB_PATH):
    """Legacy entrypoint now only migrates the schema and retires seeds."""
    init_walkin_table(db_path)
    return 0


def value(text, label):
    match = re.search(r'(?im)^\s*(?:'+label+r')\s*[:\-]\s*([^\n\r]+)', text)
    return match[1].strip() if match else ''


def event_date(date_text, time_text, zone):
    date_value = None
    for pattern in ('%Y-%m-%d', '%d %B %Y', '%d %b %Y', '%d-%m-%Y', '%d/%m/%Y'):
        try: date_value = datetime.strptime(date_text.strip(), pattern).date(); break
        except ValueError: continue
    if date_value is None: return None, None
    clock = None
    first_time = re.split(r'\s+(?:to|-)\s+', time_text)[0].strip().upper()
    for pattern in ('%I:%M %p', '%I %p', '%H:%M'):
        try: clock = datetime.strptime(first_time, pattern).time(); break
        except ValueError: continue
    try: tz = ZoneInfo(zone)
    except Exception: return None, None
    start = datetime.combine(date_value, clock or time.min, tz)
    end = datetime.combine(date_value, time.max, tz)
    return start.isoformat(), end.isoformat()


def event_from_announcement(text, url, platform, *, company=None, role=None, published_at=None):
    if not public_job_url(url) or not AI_DOMAIN.search(text): return None
    if not re.search(r'walk[ -]?in|off[ -]?campus|hiring drive', text, re.I): return None
    date_text = value(text, 'drive date|interview date|event date|date')
    reporting = value(text, 'reporting time|interview time|time')
    city = value(text, 'city|location')
    zone = value(text, 'timezone|time zone') or ('Asia/Kolkata' if re.search(r'India|Hyderabad|Bengaluru|Bangalore|Pune|Noida|Gurgaon|Chennai|Mumbai|Delhi', city, re.I) else '')
    starts, ends = event_date(date_text, reporting, zone)
    return {'company': company or value(text, 'company|employer') or 'Employer not stated',
        'role_title': role or value(text, 'role|position') or text.splitlines()[0][:160],
        'drive_dates': date_text or 'Exact date not stated', 'reporting_time': reporting or 'Reporting time not stated',
        'venue_address': value(text, 'venue|address'), 'city': city or 'City not stated',
        'experience_required': value(text, 'experience'), 'eligible_batches': value(text, 'eligible batches|batch|graduation year'),
        'source_url': url, 'source_platform': platform, 'starts_at': starts, 'ends_at': ends,
        'event_timezone': zone, 'registration_url': value(text, 'registration|apply url'),
        'evidence': {'quote': text[:12000], 'published_at': published_at, 'official_event': False},
        'verified_status': 'NEEDS_REVIEW', 'skills_required': [], 'documents_required': [],
        'notes': 'Announcement found. Confirm the employer, date, venue, eligibility and registration before travelling.'}


def structured_events(source, page):
    from urllib.parse import urljoin
    events = []
    def walk(obj):
        if isinstance(obj, list):
            for child in obj: walk(child)
        elif isinstance(obj, dict):
            types = obj.get('@type', [])
            if types == 'Event' or isinstance(types, list) and 'Event' in types:
                title = str(obj.get('name') or ''); description = str(obj.get('description') or '')
                if AI_DOMAIN.search(title+' '+description) and re.search(r'walk[ -]?in|off[ -]?campus|hiring drive|recruitment drive|career fair|job fair', title+' '+description, re.I):
                    location = obj.get('location') or {}
                    address = (location.get('address') or {}) if isinstance(location, dict) else {}
                    venue = ', '.join(str(address.get(k) or '') for k in ('streetAddress', 'addressLocality', 'addressRegion', 'postalCode', 'addressCountry') if address.get(k)) if isinstance(address, dict) else str(address)
                    organizer = obj.get('organizer') or {}; company = organizer.get('name') if isinstance(organizer, dict) else None
                    start = obj.get('startDate'); end = obj.get('endDate') or start
                    try: zoned = bool(datetime.fromisoformat(str(start).replace('Z', '+00:00')).tzinfo)
                    except ValueError: zoned = False
                    url = urljoin(source['url'], str(obj.get('url') or source['url']))
                    official = source['kind'] == 'careers' and str(company or '').casefold() == source['name'].casefold()
                    events.append({'company': company or source['name'], 'role_title': title,
                        'city': address.get('addressLocality', '') if isinstance(address, dict) else '',
                        'drive_dates': str(start or 'Exact date not stated'), 'reporting_time': str(start or 'Reporting time not stated'),
                        'venue_address': venue, 'starts_at': start if zoned else None, 'ends_at': end if zoned else None,
                        'event_timezone': 'Source UTC offset' if zoned else '', 'source_url': url, 'source_platform': source['name'],
                        'registration_url': url, 'evidence': {'quote': title+'\n'+description, 'official_event': official,
                        'cancelled': str(obj.get('eventStatus') or '').endswith(('EventCancelled', 'EventPostponed')), 'event': obj},
                        'skills_required': [], 'documents_required': []})
            for key in ('@graph', 'mainEntity', 'itemListElement'):
                if key in obj: walk(obj[key])
    for script in page.scripts:
        try: walk(json.loads(script))
        except (ValueError, TypeError): continue
    return events


def classify_event(item, now=None):
    from modules.candidate import load_candidate_profile
    now = now or datetime.now(timezone.utc)
    proof = json_object(item.get('evidence')); ends = utc_time(item.get('ends_at')); expiry = utc_time(item.get('expires_at'))
    notes = str(item.get('notes') or '')
    drive_id = str(item.get('drive_id') or '')
    if (item.get('verified_status') in {'RETIRED_SEED', 'RETIRED'}
        or 'Retired synthetic record' in notes
        or (drive_id.startswith(('walkin_', 'event_')) and not item.get('starts_at') and not proof.get('quote'))
        or (not item.get('venue_address') and not item.get('starts_at'))):
        return 'RETIRED_SEED', 'INELIGIBLE'
    if proof.get('cancelled') or ends and ends < now: return 'EXPIRED', 'INELIGIBLE'
    quote = proof.get('quote', '')
    desc = quote or (' '.join(string_list(item.get('skills_required'))) + ' ' + str(item.get('eligible_batches') or '') + ' ' + str(item.get('experience_required') or ''))
    assessment = assess_opportunity({'title': item.get('role_title'), 'company': item.get('company'),
        'description': desc, 'location': item.get('city'), 'job_url': item.get('source_url'),
        'opportunity_type': 'walkin',
        'experience_range_raw': item.get('experience_required')}, load_candidate_profile())
    verified = bool(proof.get('official_event') and quote and public_job_url(item.get('source_url'))
        and utc_time(item.get('starts_at')) and ends and item.get('venue_address') and item.get('reporting_time')
        and expiry and expiry > now and assessment['status'] == 'ELIGIBLE')
    return ('VERIFIED_ACTIVE' if verified else 'NEEDS_REVIEW'), assessment['status']


def upsert_walkin_events(events, db_path=DB_PATH):
    init_walkin_table(db_path); count = 0
    with sqlite3.connect(db_path, timeout=20) as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(walkin_drives)')}
        for incoming in events:
            item = dict(incoming); url = item.get('source_url')
            if not public_job_url(url): continue
            for key in ('registration_url', 'maps_url'):
                if not public_job_url(item.get(key)): item[key] = None
            now = datetime.now(timezone.utc)
            event_uid = json_object(item.get('evidence')).get('event', {}).get('@id', '')
            item['drive_id'] = 'event_'+hashlib.sha256((url+'|'+str(event_uid)+'|'+str(item.get('role_title'))).encode()).hexdigest()[:20]
            item.update(checked_at=now.isoformat(), updated_at=now.isoformat(), expires_at=(now+timedelta(hours=6)).isoformat())
            item['verified_status'], item['eligibility_status'] = classify_event(item, now)
            for key in ('skills_required', 'documents_required', 'evidence'):
                item[key] = json.dumps(item.get(key, {} if key == 'evidence' else []), ensure_ascii=False)
            item = {k: v for k, v in item.items() if k in columns and k not in {'id', 'created_at'}}
            item.setdefault('company', 'Employer not stated'); item.setdefault('role_title', 'Role not stated')
            for key in ('drive_dates', 'reporting_time', 'venue_address', 'city'): item.setdefault(key, '')
            names = list(item); values = [item[key] for key in names]
            db.execute('INSERT INTO walkin_drives ('+','.join(names)+',created_at) VALUES ('+','.join('?' for _ in names)+',?) '
                'ON CONFLICT(drive_id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in names if k != 'drive_id'), values+[now.isoformat()])
            count += 1
    return count


def load_cached_drives(db_path=DB_PATH):
    if not Path(db_path).is_file(): return []
    with sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro', uri=True, timeout=30.0) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='walkin_drives'").fetchone(): return []
        rows = db.execute('SELECT * FROM walkin_drives ORDER BY id').fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item['skills_required'] = string_list(item.get('skills_required')); item['documents_required'] = string_list(item.get('documents_required'))
        item['evidence'] = json_object(item.get('evidence'))
        item['verified_status'], item['eligibility_status'] = classify_event(item)
        if ('Retired synthetic record' in str(item.get('notes') or '')
            or (str(item.get('drive_id', '')).startswith(('walkin_', 'event_')) and not item.get('starts_at') and not item.get('evidence'))):
            item['verified_status'] = 'RETIRED_SEED'
        result.append(item)
    return result


def get_all_walkin_drives(city=None, query=None, verified_only=False, db_path=DB_PATH):
    items = [d for d in load_cached_drives(db_path) if d['verified_status'] not in {'RETIRED_SEED', 'EXPIRED'} and d['eligibility_status'] != 'INELIGIBLE']
    if verified_only: items = [d for d in items if d['verified_status'] == 'VERIFIED_ACTIVE']
    if city and city.lower() not in {'all', 'all cities'}:
        target = city.lower().replace('bangalore', 'bengaluru')
        items = [d for d in items if target in d.get('city', '').lower().replace('bangalore', 'bengaluru')]
    if query: items = [d for d in items if query.lower() in ' '.join(str(d.get(k) or '') for k in ('company', 'role_title', 'city', 'venue_address')).lower()]
    return items


def get_walkin_statistics(db_path=DB_PATH):
    items = get_all_walkin_drives(db_path=db_path)
    return {'total_drives': len(items), 'active_verified': sum(d['verified_status'] == 'VERIFIED_ACTIVE' for d in items),
        'needs_review': sum(d['verified_status'] == 'NEEDS_REVIEW' for d in items),
        'hyderabad': sum('hyderabad' in d.get('city', '').lower() for d in items),
        'bengaluru': sum(re.search(r'bengaluru|bangalore', d.get('city', ''), re.I) is not None for d in items),
        'pune': sum('pune' in d.get('city', '').lower() for d in items)}


async def harvest_live_walkin_drives():
    from modules.scout_service import run_cycle
    result = await run_cycle(force=True)
    return {**result, 'stats': get_walkin_statistics(), 'message': 'Sources checked; only source-backed events are listed.'}
