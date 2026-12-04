"""Independent heartbeat so a long discovery cycle cannot hide a dead worker."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEALTH_PATH = Path(os.getenv('AUTOAPPLY_HEALTH_PATH', str(ROOT/'config/scout_health.json')))


def save_health(status='running'):
    now = datetime.now(timezone.utc).isoformat()
    payload = {'status': status, 'pid': os.getpid(), 'heartbeat_at': now}
    HEALTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = HEALTH_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload), encoding='utf-8'); temporary.replace(HEALTH_PATH)
    return payload


def health_projection(now=None):
    from modules.vacancy_contract import utc_time
    try: state = json.loads(HEALTH_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError): return {'status': 'not_running', 'heartbeat_at': None}
    heartbeat = utc_time(state.get('heartbeat_at')); now = now or datetime.now(timezone.utc)
    age = (now-heartbeat).total_seconds() if heartbeat else None
    return {**state, 'status': 'online' if state.get('status') == 'running' and age is not None and 0 <= age < 90 else 'offline',
            'heartbeat_age_seconds': age}
