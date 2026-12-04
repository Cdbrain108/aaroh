"""Fair, bounded board queries derived from the saved candidate preferences."""
import asyncio
import hashlib
import json
import time
from pathlib import Path

from modules.discovery_settings import load_discovery_settings


def location_query(value):
    value = value.strip(); low = value.lower()
    if 'worldwide' in low: return 'Worldwide Remote', True, 'usa'
    if 'dubai' in low or 'uae' in low: return 'Dubai, United Arab Emirates', False, 'united arab emirates'
    if 'singapore' in low: return 'Singapore', False, 'singapore'
    if 'remote' in low: return 'Remote, India', True, 'india'
    if low in {'india', 'pan-india'}: return 'India', False, 'india'
    for country, flag in [('germany', 'germany'), ('united kingdom', 'uk'), ('canada', 'canada'), ('netherlands', 'netherlands')]:
        if country in low: return value, False, flag
    return value if 'india' in low else value+', India', False, 'india'


def board_queries(roles, locations, boards):
    # Adjacent queries cover different roles and boards. Avoid spending an entire
    # day on every city for one role before moving to the next role.
    return [(role, *location_query(locations[(index + city) % len(locations)]),
             boards[(index + city + turn) % len(boards)])
            for turn in range(len(boards)) for city in range(len(locations))
            for index, role in enumerate(roles)]


async def poll_boards(profile, search_roles=None, locations=None, force=False):
    from db.database import DB_PATH
    from modules.job_scout import scrape_via_jobspy, verify_and_ingest
    settings = load_discovery_settings()
    roles = search_roles if search_roles is not None else profile.get('career_preferences', {}).get('target_roles', [])
    places = locations if locations is not None else profile.get('career_preferences', {}).get('preferred_locations', []) or ['India']
    queries = board_queries(roles, places, settings.job_boards)
    result = {'status': 'success', 'sources_checked': 0, 'source_errors': 0, 'total_scraped': 0}
    if not queries: return result
    cursor_path = Path(DB_PATH).parent/'board_discovery_cursor.json'
    try: cursor = json.loads(cursor_path.read_text(encoding='utf-8'))
    except (OSError, ValueError): cursor = {}
    if not force and search_roles is None and locations is None and time.time()-cursor.get('last_run', 0) < settings.boards_interval_seconds:
        return {**result, 'board_queries_remaining': len(queries)}
    signature = hashlib.sha256(json.dumps(queries).encode()).hexdigest()
    offset = int(cursor.get('offset', 0)) % len(queries) if cursor.get('signature') == signature else 0
    priority_queries = board_queries(roles[:6], places[:6], settings.job_boards) or queries
    priority_signature = hashlib.sha256(json.dumps(priority_queries).encode()).hexdigest()
    priority_offset = int(cursor.get('priority_offset', 0)) % len(priority_queries) if cursor.get('priority_signature') == priority_signature else 0
    budget = min(settings.boards_queries_per_cycle, len(queries))
    priority_budget = min(len(priority_queries), max(1, budget // 2))
    priority_batch = (priority_queries + priority_queries)[priority_offset:priority_offset + priority_budget]
    seen_queries = {tuple(q) for q in priority_batch}
    wide_batch = []
    scan = offset
    for _ in range(len(queries)):
        if len(priority_batch) + len(wide_batch) >= budget:
            break
        cand = queries[scan % len(queries)]
        scan += 1
        if tuple(cand) not in seen_queries:
            seen_queries.add(tuple(cand))
            wide_batch.append(cand)
    batch = priority_batch + wide_batch
    wide_consumed = max(1 if wide_batch else 0, scan - offset)
    semaphore = asyncio.Semaphore(settings.concurrency)
    async def search(query):
        role, place, remote, country, board = query
        async with semaphore:
            try:
                leads, report = await asyncio.wait_for(scrape_via_jobspy(search_term=role, location=place,
                    results_wanted=settings.results_per_query, hours_old=settings.hours_old, sites=[board],
                    is_remote=remote, country_indeed=country), timeout=90)
                await verify_and_ingest(leads, report)
                return {'query': query, 'rows': len(leads), 'error': report.error_text or ('Adapter transport error' if report.http_errors_count else None)}
            except Exception as error: return {'query': query, 'rows': 0, 'error': type(error).__name__}
    tasks = [asyncio.create_task(search(query)) for query in batch]; outcomes = []
    try:
        for task in asyncio.as_completed(tasks):
            outcome = await task; outcomes.append(outcome)
            result['sources_checked'] += 1; result['total_scraped'] += outcome['rows']
            result['source_errors'] += int(bool(outcome['error']))
    finally:
        for task in tasks:
            if not task.done(): task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # Completed batches rotate; an interrupted batch is retried rather than
        # silently skipping the queries that never reached an adapter.
        completed_full = len(outcomes) == len(batch)
        next_offset = offset + wide_consumed if completed_full else offset
        next_priority_offset = priority_offset + len(priority_batch) if completed_full else priority_offset
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = cursor_path.with_suffix('.tmp')
        temporary.write_text(json.dumps({
            'offset': next_offset % len(queries),
            'signature': signature,
            'priority_offset': next_priority_offset % len(priority_queries),
            'priority_signature': priority_signature,
            'last_run': time.time(),
            'queries': outcomes,
            'query_total': len(queries),
        }), encoding='utf-8')
        temporary.replace(cursor_path)
    return {**result, 'status': 'partial' if result['source_errors'] else 'success',
            'board_queries_total': len(queries), 'board_queries_completed': len(outcomes),
            'board_queries_remaining': len(queries)-min(len(queries), next_offset)}
