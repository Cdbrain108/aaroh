"""Run the shared evidence-based discovery service. No direct SQL or seed data."""
import asyncio
import argparse
import json
import os
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from modules.scout_service import run_cycle, run_forever
if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    parser.add_argument('--collect-to', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--export-to', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--force-sources', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--source', action='append', help='With --once, refresh this configured feed ID. Repeat for additional feeds.')
    parser.add_argument('--no-alerts', action='store_true', help='Update the dashboard without Telegram messages.')
    parser.add_argument('--no-publish', action='store_true', help='Export local JSON without Firebase publication.')
    parser.add_argument('--publish', action='store_true', help='Publish dashboard snapshots while preserving application DRY_RUN.')
    args=parser.parse_args()
    if args.export_to:
        from modules.dashboard_export import build_projection_bundle
        from modules.discovery_settings import load_discovery_settings
        from modules.firestore_store import publish_bundle_to_firestore
        jobs, overview, bundle = build_projection_bundle()
        del jobs
        cloud = {'status': 'disabled'}
        if load_discovery_settings().hosting_publish_enabled and os.getenv('AUTOAPPLY_PUBLISH_DRY_RUN', os.getenv('DRY_RUN', 'false')).lower() != 'true':
            try:
                cloud = publish_bundle_to_firestore(bundle)
            except Exception as error:
                cloud = {'status': 'error', 'reason': type(error).__name__}
        args.export_to.write_text(json.dumps({'verified': overview['verified'], 'firestore': cloud}), encoding='utf-8')
        sys.exit(0)
    if args.collect_to:
        selected_ids = set(json.loads(os.getenv('AUTOAPPLY_SELECTED_FEEDS', '[]')))
        if selected_ids:
            from modules.discovery_lock import discovery_lock
            from modules.evidence_discovery import configured_sources, run_discovery_cycle
            feeds = [s for s in configured_sources() if s['id'] in selected_ids]
            if selected_ids != {s['id'] for s in feeds}:
                parser.error('Unknown discovery source ID.')
            with discovery_lock() as acquired:
                result = asyncio.run(run_discovery_cycle(force=True, sources=feeds)) if acquired else {'status': 'already_running'}
        else:
            from modules.job_scout import run_live_scout_and_score
            result = asyncio.run(run_live_scout_and_score(force=args.force_sources))
        if os.getenv('AAROH_EMPLOYER_DOM', '1' if os.name == 'nt' else '0') == '1':
            from modules.employer_jd import refresh_employer_jds
            try:
                result['employer_descriptions'] = asyncio.run(refresh_employer_jds())
            except Exception as error:
                result['employer_descriptions'] = {'status': 'error', 'reason': type(error).__name__}
        args.collect_to.write_text(json.dumps(result), encoding='utf-8')
        sys.exit(0)
    os.environ.setdefault('AUTOAPPLY_ISOLATE_DISCOVERY', '1')
    if args.source:
        if not args.once:
            parser.error('--source requires --once')
        os.environ['AUTOAPPLY_ISOLATE_DISCOVERY'] = '1'
    os.environ['AUTOAPPLY_SELECTED_FEEDS'] = json.dumps(args.source or [])
    if args.no_alerts: os.environ['AUTOAPPLY_DISABLE_ALERTS']='true'
    if args.no_publish: os.environ['AUTOAPPLY_PUBLISH_DRY_RUN']='true'
    elif args.publish: os.environ['AUTOAPPLY_PUBLISH_DRY_RUN']='false'
    result=asyncio.run(run_cycle() if args.once else run_forever())
    if result is not None: print(json.dumps(result, indent=2))
