"""Accumulate employers from actual discovery results, never a generated roster."""
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from modules.vacancy_contract import employer_assessment, employer_key
from modules.web_safety import public_job_url

REGISTRY = Path(__file__).resolve().parents[1] / 'db/employer_sources.json'
_registry_lock = threading.Lock()


def employer_evidence(row):
    url = str(row.get('company_url') or row.get('company_url_direct') or '')
    size = str(row.get('company_num_employees') or '')
    numbers = [int(n.replace(',', '')) for n in re.findall(r'\d[\d,]*', size)]
    if not public_job_url(url) or not numbers or '+' in size:
        return {}
    return {'name':str(row.get('company') or ''), 'category':'private', 'employee_count_max':max(numbers),
            'source_url':url, 'quote':'Company size reported by source: ' + size,
            'observed_at':datetime.now(timezone.utc).isoformat()}


def register_employers(records, path=REGISTRY):
    from modules.discovery_lock import discovery_lock
    with _registry_lock, discovery_lock('employer-registry') as acquired:
        if not acquired:
            return 0
        return _register_employers(records, path)


def _register_employers(records, path):
    path = Path(path)
    try:
        registry = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        registry = {}
    added = 0
    for row in records:
        if employer_assessment(row)['status'] == 'EXCLUDED':
            continue
        url = str(row.get('company_url_direct') or row.get('company_url') or '')
        # A source-provided company website is a discovery target, not a claim
        # that it currently hires. Social profiles remain contact evidence.
        if not public_job_url(url) or (urlsplit(url).hostname or '').endswith(('linkedin.com','indeed.com')):
            continue
        key = employer_key(row.get('company'))
        if not key:
            continue
        added += int(key not in registry)
        registry[key] = {'id':'employer-' + re.sub(r'\W+', '-', key), 'name':row['company'], 'url':url,
                         'kind':'careers', 'category':'job', 'region':'Unknown',
                         'observed_at':datetime.now(timezone.utc).isoformat(),
                         'discovered_from':row.get('job_url')}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp'); temp.write_text(json.dumps(registry,indent=2),encoding='utf-8');temp.replace(path)
    return added
