import subprocess
import json
import sqlite3
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "db/jobs_ledger.sqlite"


def sync_vm_jobs():
    print("--> 1. Fetching gcp_discovered_jobs.json from autoapply-worker VM...")
    cmd = "gcloud compute scp autoapply-worker:gcp_discovered_jobs.json scratch/vm_discovered_jobs.json --zone=us-central1-a"
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Error copying from VM: {res.stderr}")
        return 0

    with open("scratch/vm_discovered_jobs.json", "r", encoding="utf-8") as f:
        vm_jobs = json.load(f)
    print(f"--> Downloaded {len(vm_jobs)} fresh postings from VM scout.")

    from modules.job_scout import sync_jobs_from_remote_payload
    result = sync_jobs_from_remote_payload(vm_jobs)
    return result['synced_jobs_count']


if __name__ == "__main__":
    sync_vm_jobs()
