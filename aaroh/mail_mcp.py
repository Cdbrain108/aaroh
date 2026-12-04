"""Mail MCP server & scheduled résumé-matched AI job digest builder/dispatcher."""
from __future__ import annotations

import html
import json
import os
import re
import smtplib
from datetime import datetime, timezone
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from aaroh.matching import evaluate_posting, sort_ranked_jobs
from aaroh.models import ProfileInput, utc_now_iso
from aaroh.resume import build_profile_draft_from_resume
from aaroh.safety import canonicalize_url, is_public_http_url, redact_secrets
from aaroh.storage import AarohLedger, DEFAULT_DB_PATH

ROOT = Path(__file__).resolve().parents[1]
MAIL_CONFIG_PATH = ROOT / "config" / "aaroh_mail_digest.json"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE_OP = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)


def smtp_credentials() -> tuple[str, str, str]:
    user = os.getenv("GMAIL_SMTP_USER", "").strip()
    pwd = os.getenv("GMAIL_SMTP_APP_PASSWORD", "").strip()
    from_name = os.getenv("GMAIL_FROM_NAME", "Aaroh Career Terminal").strip() or "Aaroh Career Terminal"
    return user, pwd, from_name


def is_valid_email(value: str) -> bool:
    return bool(EMAIL_RE.match((value or "").strip()))


def mask_email_addr(email: str) -> str:
    raw = (email or "").strip()
    if "@" not in raw:
        return ""
    local, dom = raw.split("@", 1)
    return f"{local[:2] if len(local) >= 2 else local[:1]}***@{dom}"


def _resolve_config_path(ledger: AarohLedger, demo: bool) -> Path | None:
    if demo or ledger.db_path == ":memory:":
        return None
    dbp = Path(ledger.db_path).resolve()
    return MAIL_CONFIG_PATH if dbp == DEFAULT_DB_PATH.resolve() else dbp.with_name("aaroh_mail_digest.json")


def default_mail_digest_config() -> dict[str, Any]:
    smtp_user, smtp_pass, _ = smtp_credentials()
    live_smtp = bool(smtp_user and smtp_pass and os.getenv("DRY_RUN", "true").strip().lower() == "false")
    return {
        "enabled": live_smtp,
        "recipient_email": smtp_user,
        "interval_minutes": 180,
        "fresher_only": True,
        "max_jobs": 10,
        "skills": [],
        "resume_text": "",
        "resume_filename": "",
        "last_sent_at": None,
        "next_send_at": utc_now_iso() if live_smtp else None,
        "last_status": "idle",
        "last_error": "",
        "last_jobs_count": 0,
    }


def load_mail_digest_config(ledger: AarohLedger, *, demo: bool = False) -> dict[str, Any]:
    base = default_mail_digest_config()
    path = _resolve_config_path(ledger, demo)
    if path and path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                base.update({k: v for k, v in stored.items() if k in base})
        except (OSError, ValueError):
            pass
    if demo:
        base["enabled"] = False
    return base


def save_mail_digest_config(ledger: AarohLedger, cfg: dict[str, Any], *, demo: bool = False) -> dict[str, Any]:
    path = _resolve_config_path(ledger, demo)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        tmp.replace(path)
    return dict(cfg)


def public_mail_digest_view(cfg: dict[str, Any], *, mask_email: bool = False) -> dict[str, Any]:
    smtp_user, smtp_pass, _ = smtp_credentials()
    dry_run = os.getenv("DRY_RUN", "true").strip().lower() == "true"
    rec = str(cfg.get("recipient_email") or smtp_user or "").strip()
    rtext = str(cfg.get("resume_text") or "")
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "recipient_email": mask_email_addr(rec) if mask_email else rec,
        "interval_minutes": int(cfg.get("interval_minutes") or 360),
        "fresher_only": bool(cfg.get("fresher_only", True)),
        "max_jobs": int(cfg.get("max_jobs") or 10),
        "skills": list(cfg.get("skills") or [])[:40],
        "has_resume": bool(rtext.strip()),
        "resume_chars": len(rtext),
        "resume_filename": str(cfg.get("resume_filename") or ""),
        "last_sent_at": cfg.get("last_sent_at"),
        "next_send_at": cfg.get("next_send_at"),
        "last_status": str(cfg.get("last_status") or "idle"),
        "last_error": str(cfg.get("last_error") or ""),
        "last_jobs_count": int(cfg.get("last_jobs_count") or 0),
        "smtp_configured": bool(smtp_user and smtp_pass),
        "dry_run": dry_run,
    }


def _resolve_digest_profile(ledger: AarohLedger, *, resume_text: str = "", skills: list[str] | None = None) -> tuple[ProfileInput, bool]:
    saved = (ledger.get_profile() or {}).get("profile") or {}
    if not saved:
        try:
            from aaroh.legacy_bridge import build_original_aaroh_profile
            saved = build_original_aaroh_profile(extract_pdf=False)[0].model_dump()
        except Exception:
            saved = {}
    custom = bool(resume_text.strip() or (skills and len(skills) > 0))
    if not custom and saved:
        return ProfileInput(**saved), False
    from aaroh.resume_matcher import infer_max_experience_years
    draft = build_profile_draft_from_resume(resume_text) if resume_text.strip() else {}
    merged_skills = [str(s).strip() for s in (skills or draft.get("extracted_skills") or saved.get("skills") or []) if str(s).strip()][:40]
    merged_roles = list(draft.get("suggested_roles") or saved.get("roles") or ["AI Engineer", "Generative AI Engineer"])[:20]
    max_exp = infer_max_experience_years(resume_text) if resume_text.strip() else float(saved.get("max_experience_years") or 1.5)
    return ProfileInput(
        resume_text=resume_text or str(saved.get("resume_text") or ""),
        roles=merged_roles,
        skills=merged_skills,
        locations=list(saved.get("locations") or ["Bengaluru", "Hyderabad", "Pune", "Remote India"]),
        workplace=saved.get("workplace") or "any",
        max_experience_years=max_exp,
        portfolio_projects=list(saved.get("portfolio_projects") or []),
    ), True


def build_resume_mail_digest(
    ledger: AarohLedger,
    legacy_path: Path | None = None,
    *,
    recipient_email: str = "",
    fresher_only: bool = True,
    resume_text: str = "",
    skills: list[str] | None = None,
    max_jobs: int = 10,
) -> dict[str, Any]:
    """Rank active v2 + legacy AI jobs against résumé/skills and render text + HTML digest."""
    from aaroh.legacy_search import search_legacy_opportunities
    from aaroh.resume_matcher import _posting_from_dict

    profile, custom = _resolve_digest_profile(ledger, resume_text=resume_text, skills=skills)
    limit = max(3, min(25, int(max_jobs or 10)))
    v2_rows = [r for r in ledger.list_jobs_with_details() if r.get("active")]
    leg_rows = (
        search_legacy_opportunities(
            legacy_path,
            profile=profile,
            track="all",
            page=1,
            page_size=40,
            fresher_only=fresher_only,
            sort="similarity",
        ).get("items", [])
        if legacy_path and legacy_path.is_file()
        else []
    )

    seen_urls: set[str] = set()
    scored: list[dict[str, Any]] = []
    for row in [*v2_rows, *leg_rows]:
        url = str(row.get("official_apply_url") or row.get("job_url") or row.get("source_url") or "").strip()
        if not is_public_http_url(url):
            continue
        canon = canonicalize_url(url)
        if canon in seen_urls:
            continue
        seen_urls.add(canon)
        posting = _posting_from_dict(row)
        if posting is not None:
            bd_obj = evaluate_posting(posting, profile)
            bd = bd_obj.model_dump(mode="json")
            score, elig = bd_obj.score, bd_obj.eligibility.value
        else:
            bd = row.get("breakdown")
            if not isinstance(bd, dict):
                continue
            score = int(row.get("match_score") or bd.get("score") or 0)
            elig = str(row.get("match_eligibility") or bd.get("eligibility") or "review_needed")
        fresher_fit = str(bd.get("fresher_fit") or row.get("fresher_fit") or "undisclosed")
        if (fresher_only and fresher_fit == "experienced_only") or elig == "ineligible":
            continue
        scored.append({
            "job_id": str(row.get("job_id") or ""), "title": str(row.get("title") or ""),
            "company": str(row.get("company") or ""), "location": str(row.get("location") or "India / Remote"),
            "match_score": score, "match_eligibility": elig, "official_apply_url": url,
            "breakdown": bd, "posted_at": row.get("posted_at"),
        })

    # Prioritize strong high-similarity matches & freshly discovered roles over low-relevance fillers
    strong = [
        j for j in scored
        if float((j.get("breakdown") or {}).get("similarity_score") or 0.0) >= 45.0
        or (int(j.get("match_score") or 0) >= 60 and len((j.get("breakdown") or {}).get("matched_skills") or []) >= 2)
    ]
    pool = strong if len(strong) >= min(3, limit) else scored
    ranked = sort_ranked_jobs(pool, sort_by="similarity")
    ranked = sorted(
        ranked,
        key=lambda j: (
            -round(
                float((j.get("breakdown") or {}).get("similarity_score") or 0.0)
                + (4.0 if (j.get("breakdown") or {}).get("recency_bucket") == "priority_72h" else 1.5 if (j.get("breakdown") or {}).get("recency_bucket") == "within_7d" else 0.0),
                1,
            ),
            -int(j.get("match_score") or 0),
        ),
    )
    top_jobs = [{
        "job_id": j["job_id"], "title": j["title"], "company": j["company"], "location": j["location"],
        "score": int(j.get("match_score") or 0),
        "similarity_score": round(float((j.get("breakdown") or {}).get("similarity_score") or 0.0), 1),
        "eligibility": j.get("match_eligibility") or "review_needed",
        "fresher_fit": (j.get("breakdown") or {}).get("fresher_fit") or "undisclosed",
        "matched_skills": list((j.get("breakdown") or {}).get("matched_skills") or [])[:6],
        "official_apply_url": j["official_apply_url"],
    } for j in ranked[:limit]]

    date_str = datetime.now(timezone.utc).strftime("%d %b %Y")
    subject = f"[Aaroh AI Digest] Top {len(top_jobs)} Resume-Matched Roles ({date_str})"
    text_lines = [f"Aaroh Career Terminal — Resume-Matched AI Jobs Digest ({date_str})", ""]
    html_items: list[str] = []
    for idx, j in enumerate(top_jobs, 1):
        sk = ", ".join(j["matched_skills"]) or "Profile match"
        text_lines.append(f"{idx}. {j['title']} @ {j['company']} ({j['location']})\n   Match: {j['score']}/100 | JD Sim: {j['similarity_score']}% | Skills: {sk}\n   Apply: {j['official_apply_url']}")
        html_items.append(
            f"<li style='margin-bottom:10px;padding:12px;border:1px solid #d7dfec;border-radius:10px;'>"
            f"<strong>{html.escape(j['title'])}</strong> &mdash; {html.escape(j['company'])}"
            f"<div style='color:#4b5563;font-size:13px;'>{html.escape(j['location'])} &middot; Score {j['score']}/100 &middot; JD Sim {j['similarity_score']}%</div>"
            f"<div style='font-size:12px;color:#1f2937;margin-top:4px;'>Skills: {html.escape(sk)}</div>"
            f"<a href='{html.escape(j['official_apply_url'])}' style='color:#315de6;font-size:12px;'>Apply on official link &rarr;</a></li>"
        )
    if not top_jobs:
        text_lines.append("No matching roles found yet. Run discovery or widen filters.")
        html_items.append("<li>No matching roles found yet. Run discovery or widen filters.</li>")
    preview_html = (
        "<html><body style='font-family:Inter,Segoe UI,sans-serif;background:#f6f7fb;padding:20px;color:#0f172a;'>"
        "<div style='max-width:640px;margin:0 auto;background:#fff;border-radius:14px;padding:24px;border:1px solid #e2e8f0;'>"
        f"<h2 style='margin-top:0;color:#315de6;'>Aaroh Resume-Matched Job Digest</h2>"
        f"<p style='color:#475569;font-size:14px;'>Top {len(top_jobs)} matched roles ({'Fresher-filtered' if fresher_only else 'All levels'}) &middot; {date_str}</p>"
        f"<ul style='list-style:none;padding:0;margin:16px 0;'>{''.join(html_items)}</ul></div></body></html>"
    )
    return {
        "recipient_email": recipient_email.strip(), "subject": subject, "jobs_included": len(top_jobs),
        "matched_count": len(ranked), "top_jobs": top_jobs, "preview_text": "\n".join(text_lines), "preview_html": preview_html,
    }


def deliver_resume_mail_digest(
    ledger: AarohLedger, legacy_path: Path | None = None, *, recipient_email: str = "", fresher_only: bool = True,
    resume_text: str = "", skills: list[str] | None = None, max_jobs: int = 10, preview_only: bool = False,
) -> dict[str, Any]:
    """Build and send (or honestly dry-run/preview) the résumé-matched job digest via Gmail SMTP."""
    smtp_user, smtp_pass, from_name = smtp_credentials()
    target = (recipient_email or smtp_user or "").strip()
    dry_run = os.getenv("DRY_RUN", "true").strip().lower() == "true"
    smtp_ok = bool(smtp_user and smtp_pass)
    digest = build_resume_mail_digest(ledger, legacy_path, recipient_email=target, fresher_only=fresher_only, resume_text=resume_text, skills=skills, max_jobs=max_jobs)
    tool_name = "preview_resume_mail_digest" if preview_only else "send_resume_mail_digest"
    if preview_only:
        status, msg = "preview", f"Generated preview digest with {digest['jobs_included']} matched roles."
    elif dry_run or not smtp_ok:
        why = "DRY_RUN=true" if dry_run else "GMAIL_SMTP_USER/GMAIL_SMTP_APP_PASSWORD not configured"
        status, msg = "dry_run", f"Dry-run preview ({why}): {digest['jobs_included']} matched roles prepared; no email transmitted."
    elif not is_valid_email(target):
        status, msg = "error", "Provide a valid recipient email address before sending live digest."
    else:
        try:
            mime = MIMEMultipart("alternative")
            mime["From"], mime["To"], mime["Subject"] = f"{from_name} <{smtp_user}>", target, Header(digest["subject"], "utf-8").encode()
            mime.attach(MIMEText(digest["preview_text"], "plain", "utf-8"))
            mime.attach(MIMEText(digest["preview_html"], "html", "utf-8"))
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as srv:
                srv.login(smtp_user, smtp_pass)
                srv.sendmail(smtp_user, target, mime.as_bytes())
            status, msg = "sent", f"Sent digest with {digest['jobs_included']} matched jobs to {target}."
        except Exception as exc:
            status, msg = "error", f"SMTP delivery failed: {redact_secrets(str(exc))[:180]}"
    ledger.record_telemetry(
        run_id="mail-digest", category="mcp", provider="aaroh-mail", tool_or_route=tool_name,
        status_class="error" if status == "error" else "ok", usage={"jobs_included": digest["jobs_included"], "status": status, "dry_run": dry_run},
    )
    return {"status": status, "message": msg, **digest, "dry_run": dry_run, "smtp_configured": smtp_ok, "mcp_tool": tool_name, "sent_at": utc_now_iso() if status == "sent" else None}


def create_mail_mcp_server(ledger: AarohLedger, legacy_path: Path | None = None) -> MCPServer:
    """Create the Aaroh Mail MCP server exposing preview & send digest tools."""
    server = MCPServer(name="aaroh-mail", title="Aaroh Mail MCP", version="1.0.0", instructions="Preview and send résumé-matched AI job digests via Gmail SMTP with DRY_RUN safety.")

    @server.tool(name="preview_resume_mail_digest", description="Rank matched AI jobs against résumé/skills and return digest preview.", annotations=READ_ONLY, structured_output=True)
    def preview_resume_mail_digest(recipient_email: str = "", fresher_only: bool = True, resume_text: str = "", skills: list[str] | None = None, max_jobs: int = 10) -> dict[str, Any]:
        return deliver_resume_mail_digest(ledger, legacy_path, recipient_email=recipient_email, fresher_only=fresher_only, resume_text=resume_text, skills=skills, max_jobs=max_jobs, preview_only=True)

    @server.tool(name="send_resume_mail_digest", description="Send or dry-run résumé-matched AI job digest email via Mail MCP.", annotations=WRITE_OP, structured_output=True)
    def send_resume_mail_digest(recipient_email: str = "", fresher_only: bool = True, resume_text: str = "", skills: list[str] | None = None, max_jobs: int = 10, preview_only: bool = False) -> dict[str, Any]:
        return deliver_resume_mail_digest(ledger, legacy_path, recipient_email=recipient_email, fresher_only=fresher_only, resume_text=resume_text, skills=skills, max_jobs=max_jobs, preview_only=preview_only)

    return server


def main() -> None:
    db_path = os.getenv("AAROH_DB_PATH") or str(DEFAULT_DB_PATH)
    legacy = Path(os.getenv("AUTOAPPLY_DB_PATH") or DEFAULT_DB_PATH.with_name("jobs_ledger.sqlite"))
    create_mail_mcp_server(AarohLedger(db_path), legacy).run(transport="stdio")


if __name__ == "__main__":
    main()
