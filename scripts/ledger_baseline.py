"""Read-only ledger inventory: do not import database.py (which initializes paths)."""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def inventory(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT status,description,date_posted FROM jobs_ledger").fetchall()
        def unparseable(value):
            try:
                datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                return False
            except (ValueError, TypeError):
                return True
        def short(value):
            return value is None or str(value).strip().lower() in {"nan", "none"} or len(str(value).strip()) < 40
        return {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "integrity_check": connection.execute("PRAGMA integrity_check").fetchone()[0],
            "rows": len(rows),
            "by_status": dict(connection.execute("SELECT status,count(*) FROM jobs_ledger GROUP BY status")),
            "by_portal": dict(connection.execute("SELECT portal,count(*) FROM jobs_ledger GROUP BY portal")),
            "missing_or_short_descriptions": sum(short(r[1]) for r in rows),
            "ready_missing_or_short_descriptions": sum(short(r[1]) and r[0] == "READY_TO_APPLY" for r in rows),
            "unparseable_iso_dates": sum(unparseable(r[2]) for r in rows),
            "date_values": sorted(set(str(r[2]) for r in rows)),
        }
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="db/jobs_ledger.sqlite")
    args = parser.parse_args()
    result = inventory(Path(args.database))
    Path("scratch").mkdir(exist_ok=True)
    Path("scratch/baseline_ledger_pc.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
