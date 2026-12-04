"""Read-only source probe. Never imports the app, dotenv, or the production DB.

Run one source per process: python scripts/source_probe.py --site naukri --host pc
HTTP observation records status and origin/path only; no headers/cookies/query values.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import logging
import math
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def clean(value):
    if value is None or str(value).strip().lower() in {"nan", "none", "nat", "<na>"}:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return str(value)


def safe_url(url):
    p = urlsplit(str(url))
    return urlunsplit((p.scheme, p.hostname or "", p.path, "", ""))


def safe_message(message):
    return re.sub(r"https?://[^\s\]\)]+", lambda m: safe_url(m.group()), str(message))[:2000]


def probe(site, host, hours=72, descriptions=True, limit=5):
    started = time.monotonic()
    report = {
        "source": site, "machine": host,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "query": {"search_term": "Generative AI Engineer", "location": "Hyderabad, India",
                  "results_wanted": limit, "hours_old": hours,
                  "linkedin_fetch_description": descriptions, "fetch_description": descriptions},
        "packages": {}, "http": [], "logs": [], "rows": [], "exception": None,
        "status": "ERROR", "blocked": False,
    }
    for name in ["python-jobspy", "ddgs", "duckduckgo-search"]:
        try:
            report["packages"][name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            report["packages"][name] = None

    class Capture(logging.Handler):
        def emit(self, record):
            report["logs"].append({"level": record.levelname, "text": safe_message(record.getMessage())})

    def instrument(session_type):
        original = session_type.request

        def request(self, method, url, *args, **kwargs):
            if report["blocked"]:
                raise RuntimeError("Source stopped after block; no further requests this run")
            kwargs["timeout"] = 20
            try:
                response = original(self, method, url, *args, **kwargs)
                final = safe_url(response.url)
                report["http"].append({"url": safe_url(url), "status": response.status_code, "final_url": final})
                if response.status_code in {401, 403, 406, 429} or "authwall" in final or "/login" in final:
                    report["blocked"] = True
                return response
            except Exception as exc:
                report["http"].append({"url": safe_url(url), "error": safe_message(exc), "type": type(exc).__name__})
                raise

        session_type.request = request

    try:
        import requests
        from curl_cffi.requests import Session as CurlSession
        from jobspy import scrape_jobs

        instrument(requests.Session)
        instrument(CurlSession)
        for name, logger in logging.Logger.manager.loggerDict.items():
            if isinstance(logger, logging.Logger) and "jobspy" in name.lower():
                logger.handlers = [Capture()]
                logger.propagate = False
        df = scrape_jobs(site_name=[site], country_indeed="india", verbose=2,
                         description_format="markdown", **report["query"])
        report["columns"] = list(df.columns) if df is not None else []
        if df is not None:
            for row in df.to_dict(orient="records"):
                item = {k: clean(v) for k, v in row.items()}
                item["description_length"] = len(item.get("description") or "")
                report["rows"].append(item)
        if report["blocked"]:
            report["status"] = "RATE_LIMITED" if any(h.get("status") == 429 for h in report["http"]) else "BLOCKED"
        elif report["rows"]:
            report["status"] = "WORKS"
        elif any(h.get("error") or h.get("status", 200) >= 400 for h in report["http"]) or any(l["level"] == "ERROR" for l in report["logs"]):
            report["status"] = "ERROR"
        else:
            report["status"] = "EMPTY"
    except Exception as exc:
        report["exception"] = {"type": type(exc).__name__, "text": safe_message(exc)}
    report["rows_returned"] = len(report["rows"])
    report["duration_seconds"] = round(time.monotonic() - started, 3)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True, choices=["linkedin", "naukri", "indeed", "glassdoor", "google"])
    parser.add_argument("--host", required=True, choices=["pc", "vm"])
    parser.add_argument("--hours", type=int, default=72)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--no-descriptions", action="store_true")
    args = parser.parse_args()
    result = probe(args.site, args.host, args.hours, not args.no_descriptions, args.limit)
    output = Path("scratch") / f"baseline_{args.site}_{args.host}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in {"rows", "columns", "logs"}}, indent=2))
