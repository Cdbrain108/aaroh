"""Firestore REST v1 read-model publisher and sync state tracker.

Publishes source-owned public collections (`public_meta`, `public_jobs_summary`,
`public_job_details`, `public_walkins`, `public_updates`, `public_sources`,
`public_organizations`, `public_contacts`) without ever touching `users/{uid}`
private decision or profile documents.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID", "samvaad-ai-db3a1")
DEFAULT_SA_PATH = Path(
    os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH", str(ROOT / "config/firebase-service-account.json"))
)
DEFAULT_STATE_PATH = Path(
    os.getenv("AUTOAPPLY_FIRESTORE_SYNC_STATE", str(ROOT / "db/firestore_sync_state.json"))
)

_token_cache: Dict[str, Any] = {"token": None, "expires_at": 0.0, "sa_path": None}


def safe_doc_id(raw: str, fallback_prefix: str = "doc") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "")).strip("._-")
    if not cleaned or len(cleaned) > 120 or cleaned.startswith("__"):
        digest = hashlib.sha256(str(raw or "").encode("utf-8")).hexdigest()[:24]
        return f"{fallback_prefix}_{digest}"
    return cleaned


def encode_value(value: Any) -> Dict[str, Any]:
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [encode_value(v) for v in value]}}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {str(k): encode_value(v) for k, v in value.items()}}}
    return {"stringValue": str(value)}


def encode_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {str(k): encode_value(v) for k, v in payload.items()}


def decode_value(val: Dict[str, Any]) -> Any:
    if not isinstance(val, dict):
        return val
    if "nullValue" in val:
        return None
    if "booleanValue" in val:
        return bool(val["booleanValue"])
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "timestampValue" in val:
        return val["timestampValue"]
    if "arrayValue" in val:
        return [decode_value(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: decode_value(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def decode_document(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {k: decode_value(v) for k, v in (doc.get("fields") or {}).items()}


def firestore_base_url(project_id: str = DEFAULT_PROJECT_ID) -> str:
    emulator = os.getenv("FIRESTORE_EMULATOR_HOST", "").strip()
    if emulator:
        scheme = "http://" if not emulator.startswith(("http://", "https://")) else ""
        return f"{scheme}{emulator.rstrip('/')}/v1/projects/{project_id}/databases/(default)"
    return f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/(default)"


def get_service_account_token(
    sa_path: Optional[Path] = None,
    client: Optional[httpx.Client] = None,
) -> Optional[str]:
    if os.getenv("FIRESTORE_EMULATOR_HOST", "").strip():
        return "owner"

    env_tok = os.getenv("FIREBASE_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok

    path = Path(sa_path or DEFAULT_SA_PATH)
    now = time.time()
    if (
        _token_cache["token"]
        and _token_cache["sa_path"] == str(path)
        and now < _token_cache["expires_at"] - 60
    ):
        return _token_cache["token"]

    if path.is_file() and path.stat().st_size > 0:
        try:
            sa = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sa = None
        if isinstance(sa, dict) and sa.get("client_email") and sa.get("private_key"):
            import jwt

            iat = int(now)
            exp = iat + 3600
            assertion = jwt.encode(
                {
                    "iss": sa["client_email"],
                    "scope": "https://www.googleapis.com/auth/datastore",
                    "aud": sa.get("token_uri", "https://oauth2.googleapis.com/token"),
                    "iat": iat,
                    "exp": exp,
                },
                sa["private_key"],
                algorithm="RS256",
            )

            own = client is None
            http = client or httpx.Client(timeout=15.0)
            try:
                resp = http.post(
                    sa.get("token_uri", "https://oauth2.googleapis.com/token"),
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                        "assertion": assertion,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                access_token = data["access_token"]
                _token_cache.update(
                    token=access_token,
                    expires_at=now + int(data.get("expires_in", 3600)),
                    sa_path=str(path),
                )
                return access_token
            finally:
                if own:
                    http.close()

    # Fallback: use existing authenticated Firebase CLI session token (refreshed via firebase CLI if needed)
    if sa_path is not None:
        return None
    cli_cfg = Path(os.getenv("FIREBASE_TOOLS_CONFIG", str(Path.home() / ".config/configstore/firebase-tools.json")))
    if cli_cfg.is_file():
        try:
            data = json.loads(cli_cfg.read_text(encoding="utf-8"))
            tokens = data.get("tokens") or {}
            exp_ms = float(tokens.get("expires_at") or 0)
            if not tokens.get("access_token") or (exp_ms and exp_ms / 1000.0 < now + 90):
                import shutil, subprocess
                fb = shutil.which("firebase") or shutil.which("firebase.cmd")
                if fb:
                    subprocess.run([fb, "projects:list", "--non-interactive"], capture_output=True, timeout=20, shell=os.name == "nt")
                    data = json.loads(cli_cfg.read_text(encoding="utf-8"))
                    tokens = data.get("tokens") or {}
            if tokens.get("access_token"):
                return tokens["access_token"]
        except Exception:
            pass
    return None


def _doc_digest(payload: Dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()[:20]


def _iso_timestamp(value: Any) -> float:
    if not value:
        return 0.0
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, TypeError):
        return 0.0


def build_firestore_collections(bundle: Dict[str, Any]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Converts exported dashboard projection bundle into collection -> {doc_id: payload}."""
    overview = dict(bundle.get("overview") or {})
    manifest = dict(bundle.get("manifest") or {})
    discovery = dict(bundle.get("discovery") or {})
    walkins = list((bundle.get("walkins") or {}).get("items") or [])
    orgs = list((bundle.get("organizations") or {}).get("items") or [])
    contacts = list((bundle.get("hr_leads") or {}).get("items") or [])
    updates = list(discovery.get("updates") or [])
    sources = list(discovery.get("sources") or [])
    detail_map = dict(bundle.get("detail_map") or {})

    # Public summary records come from active + excluded jobs (excluding private fields)
    all_summaries = list((bundle.get("all_public_jobs") or []))
    summaries_col: Dict[str, Dict[str, Any]] = {}
    details_col: Dict[str, Dict[str, Any]] = {}

    for job in all_summaries:
        jid = safe_doc_id(job.get("job_id") or "")
        if not jid:
            continue
        is_excluded = (
            not job.get("shortlist_ready")
            and (job.get("assessment", {}).get("status") or job.get("eligibility_status")) == "INELIGIBLE"
        ) or job.get("availability_status") == "CLOSED"
        scope = "shortlist" if job.get("shortlist_ready") else ("excluded" if is_excluded else "review")
        desc = str(job.get("description") or "")
        summary_doc = {
            **{k: v for k, v in job.items() if k != "description"},
            "description_preview": desc[:420],
            "description_truncated": len(desc) > 420,
            "scope": scope,
            "sort_id": int(job.get("id") or 0),
            "posted_at_ts": _iso_timestamp(job.get("posted_at") or job.get("date_posted") or job.get("created_at")),
            "created_at_ts": _iso_timestamp(job.get("created_at") or job.get("updated_at")),
            "company_lower": str(job.get("company") or "").casefold(),
            "fit_score": float(job.get("fit_score") or 0),
        }
        summaries_col[jid] = summary_doc
        if jid in detail_map:
            details_col[jid] = detail_map[jid]

    walkins_col = {
        safe_doc_id(w.get("drive_id") or w.get("source_url") or str(idx), "walkin"): w
        for idx, w in enumerate(walkins)
    }
    updates_col = {
        safe_doc_id(u.get("id") or u.get("url") or str(idx), "upd"): u
        for idx, u in enumerate(updates)
    }
    sources_col = {
        safe_doc_id(s.get("id") or s.get("url") or str(idx), "src"): s
        for idx, s in enumerate(sources)
    }
    orgs_col = {
        safe_doc_id(o.get("name") or str(idx), "org"): o
        for idx, o in enumerate(orgs[:500])
    }
    contacts_col = {
        safe_doc_id(f"{c.get('company','')}_{c.get('email') or c.get('linkedin') or c.get('name')}", "cnt"): c
        for c in contacts
    }

    meta_col = {
        "overview": overview,
        "manifest": manifest,
        "discovery_summary": {
            "runtime": discovery.get("runtime") or {},
            "worker": discovery.get("worker") or {},
            "coverage": discovery.get("coverage") or {},
            "updated_at": discovery.get("updated_at"),
            "sources_count": len(sources),
            "updates_count": len(updates),
            "contacts_count": len(contacts),
        },
    }

    return {
        "public_meta": meta_col,
        "public_jobs_summary": summaries_col,
        "public_job_details": details_col,
        "public_walkins": walkins_col,
        "public_updates": updates_col,
        "public_sources": sources_col,
        "public_organizations": orgs_col,
        "public_contacts": contacts_col,
    }


def _commit_writes(
    client: httpx.Client,
    base_url: str,
    token: str,
    writes: List[Dict[str, Any]],
    chunk_size: int = 200,
) -> int:
    committed = 0
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    for i in range(0, len(writes), chunk_size):
        batch = writes[i : i + chunk_size]
        resp = client.post(f"{base_url}/documents:commit", headers=headers, json={"writes": batch})
        resp.raise_for_status()
        committed += len(batch)
    return committed


def publish_bundle_to_firestore(
    bundle: Dict[str, Any],
    *,
    project_id: str = DEFAULT_PROJECT_ID,
    sa_path: Optional[Path] = None,
    state_path: Optional[Path] = None,
    client: Optional[httpx.Client] = None,
    force_full: bool = False,
) -> Dict[str, Any]:
    """Incrementally upserts/deletes Firestore public collections using safe diff tracking."""
    sync_file = Path(state_path or DEFAULT_STATE_PATH)
    token = get_service_account_token(sa_path=sa_path, client=client)
    if not token:
        return {
            "status": "unconfigured",
            "reason": "Firebase service account key is not configured.",
            "writes": 0,
            "deletes": 0,
        }

    collections = build_firestore_collections(bundle)
    try:
        previous = {} if force_full else json.loads(sync_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}

    base_url = firestore_base_url(project_id)
    doc_prefix = f"projects/{project_id}/databases/(default)/documents"
    writes: List[Dict[str, Any]] = []
    next_state: Dict[str, Dict[str, str]] = {}
    upserts = 0
    deletes = 0

    own = client is None
    http = client or httpx.Client(timeout=30.0)
    committed = 0
    try:
        # Keep at most one encoded commit in memory on the discovery VM.
        for col_name, docs in collections.items():
            prev_col = previous.get(col_name, {})
            curr_hashes = {}
            for doc_id, payload in docs.items():
                content = payload
                if col_name in {'public_jobs_summary', 'public_job_details'}:
                    content = {k: v for k, v in payload.items() if k not in {'generation_id', 'exported_at'}}
                digest = _doc_digest(content)
                curr_hashes[doc_id] = digest
                if prev_col.get(doc_id) == digest:
                    continue
                writes.append({'update': {'name': f'{doc_prefix}/{col_name}/{doc_id}', 'fields': encode_fields(payload)}})
                upserts += 1
                if len(writes) >= 80:
                    committed += _commit_writes(http, base_url, token, writes)
                    writes.clear()
            for doc_id in prev_col.keys() - curr_hashes.keys():
                writes.append({'delete': f'{doc_prefix}/{col_name}/{doc_id}'})
                deletes += 1
                if len(writes) >= 80:
                    committed += _commit_writes(http, base_url, token, writes)
                    writes.clear()
            next_state[col_name] = curr_hashes
        if writes:
            committed += _commit_writes(http, base_url, token, writes)
    except Exception as exc:
        return {
            "status": "error",
            "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
            "writes": 0,
            "deletes": 0,
        }
    finally:
        if own:
            http.close()

    sync_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = sync_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(next_state, separators=(",", ":")), encoding="utf-8")
    tmp.replace(sync_file)

    return {
        "status": "published",
        "project_id": project_id,
        "writes": upserts,
        "deletes": deletes,
        "committed": committed,
        "published_at": datetime.now(timezone.utc).isoformat(),
    }
