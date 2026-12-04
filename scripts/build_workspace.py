"""Build one static bundle from canonical sources; never fabricate export records."""
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def build():
    from modules.snapshot_publication import ensure_static_bundle
    ensure_static_bundle()
    from modules.dashboard_export import sync_jobs
    jobs,overview=sync_jobs()
    return {'records':len(jobs),'verified':overview['verified']}

if __name__=='__main__':
    print(build())
