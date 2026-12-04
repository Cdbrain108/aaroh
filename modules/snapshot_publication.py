"""Publish completed bundles (Firestore read model + Firebase Hosting CDN fallback)."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def compute_build_id() -> str:
    h = hashlib.sha256()
    for rel in (
        'static/workspace.js',
        'static/workspace.css',
        'templates/index.html',
        'firebase_deploy/firestore.rules',
    ):
        p = ROOT / rel
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def ensure_static_bundle():
    build_id = compute_build_id()
    built_at = datetime.now(timezone.utc).isoformat()
    for target in [ROOT / 'firebase_deploy/release', ROOT / 'firebase_deploy/public']:
        target.mkdir(parents=True, exist_ok=True)
        (target / 'static').mkdir(parents=True, exist_ok=True)
        for name in ['workspace.js', 'workspace.css', 'icons.svg', 'logo.png', 'access-gate.js', 'app.js']:
            src = ROOT / 'static' / name
            if src.is_file():
                shutil.copy2(src, target / 'static' / name)
        if (ROOT / 'templates/index.html').is_file():
            html = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
            # Ensure canonical bundle carries explicit build ID for cache busting and verification
            html = re.sub(r'workspace\.js(?:\?v=[^"\']+)?', f'workspace.js?v={build_id}', html)
            html = re.sub(r'workspace\.css(?:\?v=[^"\']+)?', f'workspace.css?v={build_id}', html)
            (target / 'index.html').write_text(html, encoding='utf-8')
            (target / '404.html').write_text(html, encoding='utf-8')
        build_meta = {'build_id': build_id, 'built_at': built_at}
        (target / 'build.json').write_text(json.dumps(build_meta), encoding='utf-8')
    if (ROOT / 'templates/index.html').is_file():
        shutil.copy2(ROOT / 'templates/index.html', ROOT / 'static/workspace.html')
    return build_id


async def publish_snapshot(enabled=True, bundle=None, firestore_result=None):
    if not enabled or os.getenv('AUTOAPPLY_PUBLISH_DRY_RUN', os.getenv('DRY_RUN', 'false')).lower() == 'true':
        return {'status': 'disabled', 'reason': 'Hosting publication disabled or dry run.'}

    build_id = ensure_static_bundle()
    firestore_result = firestore_result or {'status': 'skipped', 'reason': 'No projection bundle provided.'}
    if bundle is not None:
        from modules.firestore_store import publish_bundle_to_firestore
        firestore_result = await asyncio.to_thread(publish_bundle_to_firestore, bundle)

    firebase = shutil.which('firebase') or shutil.which('firebase.cmd')
    if not firebase:
        return {
            'status': 'published' if firestore_result.get('status') == 'published' else 'unavailable',
            'reason': 'Firebase CLI is not installed.',
            'build_id': build_id,
            'firestore': firestore_result,
        }
    try:
        process = await asyncio.to_thread(
            subprocess.run,
            [firebase, 'deploy', '--only', 'hosting', '--project', 'samvaad-ai-db3a1', '--non-interactive'],
            cwd=str(ROOT / 'firebase_deploy'),
            capture_output=True,
            text=True,
            timeout=420,
            shell=os.name == 'nt',
        )
        # CLI output stays out of public snapshots; it may contain account details.
        log = ROOT / 'output/continuous-scout-publication.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(process.stdout + '\n' + process.stderr, encoding='utf-8')
        return {
            'status': 'published' if process.returncode == 0 else 'error',
            'exit_code': process.returncode,
            'build_id': build_id,
            'firestore': firestore_result,
            'published_at': datetime.now(timezone.utc).isoformat(),
        }
    except Exception as error:
        return {
            'status': 'error',
            'reason': type(error).__name__,
            'build_id': build_id,
            'firestore': firestore_result,
        }
