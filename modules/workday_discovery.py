"""Poll configured employer Workday boards with a durable page cursor."""
from urllib.parse import urlsplit

from modules.evidence_discovery import get_response, job_record, resolve_public_host
from modules.opportunity_policy import AI_DOMAIN


async def poll_workday(client, source, previous):
    parts = urlsplit(source['url']); tenant = parts.hostname.split('.')[0]
    site = parts.path.strip('/').split('/')[-1]
    endpoint = f'https://{parts.hostname}/wday/cxs/{tenant}/{site}'
    await resolve_public_host(endpoint)
    offset = int(previous.get('page_offset', 0))
    response = await client.post(endpoint+'/jobs', json={'limit': 20, 'offset': offset,
        'searchText': 'AI', 'appliedFacets': {}}, follow_redirects=False)
    response.raise_for_status(); payload = response.json(); jobs = []
    for row in payload.get('jobPostings', []):
        if not AI_DOMAIN.search(row.get('title', '')): continue
        path = row.get('externalPath', '')
        if not path.startswith('/job/'): continue
        detail = await get_response(client, endpoint+path); detail.raise_for_status()
        info = detail.json().get('jobPostingInfo') or {}
        job = job_record(source, info.get('title') or row['title'],
            source['url'].rstrip('/')+path, info.get('jobDescription') or '',
            info.get('location') or row.get('locationsText') or '', info.get('startDate'))
        job['company'] = info.get('companyName') or source['name']
        jobs.append(job)
    total = int(payload.get('total', 0)); next_offset = offset+20 if offset+20 < total else 0
    return {'state': 'WORKS' if jobs else 'EMPTY', 'jobs': jobs, 'updates': [], 'walkins': [],
            'contacts': [], 'page_offset': next_offset, 'error': None}
