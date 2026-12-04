"""Optional, disabled-by-default read-only Hunter contact enrichment adapter."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from aaroh.models import ContactChannel, utc_now_iso
from aaroh.safety import extract_registrable_domain, redact_secrets, stable_hash
from aaroh.storage import AarohLedger

ALLOWED_HUNTER_OPS = {"domain_search", "email_verifier"}


class HunterReadOnlyClient:
    """Strictly read-only domain lookup & verifier capped per week; never sends campaigns."""

    def __init__(
        self,
        ledger: AarohLedger,
        *,
        weekly_cap: int = 5,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.ledger = ledger
        self.weekly_cap = weekly_cap
        self.http_client = http_client

    async def lookup_company_contacts(
        self,
        *,
        company_id: str,
        domain: str,
        mode: str,
        run_id: str,
        enabled: bool = False,
    ) -> list[ContactChannel]:
        if not enabled:
            return []
        clean_domain = extract_registrable_domain(domain)
        if not clean_domain or clean_domain.endswith(".example"):
            return []

        existing = [
            c for c in self.ledger.list_contacts(company_id)
            if c.get("provenance") == "vendor_found"
        ]
        if existing:
            return []  # cached by company/domain

        api_key = os.getenv("HUNTER_API_KEY", "").strip()
        if not api_key or mode == "fixture":
            return []

        week_key = datetime.now(timezone.utc).strftime("%Y-W%W")
        allowed, reason = self.ledger.reserve_quota(
            quota_key="hunter_weekly",
            period_key=week_key,
            units=1,
            budget_units=self.weekly_cap,
            usd=0.0,
            budget_usd=0.0,
        )
        if not allowed:
            self.ledger.record_telemetry(
                run_id=run_id,
                category="contact",
                provider="hunter",
                tool_or_route="domain_search",
                status_class="budget_exhausted",
                fallback_reason=reason,
            )
            return []

        owns_client = self.http_client is None
        client = self.http_client or httpx.AsyncClient()
        try:
            resp = await client.get(
                "https://api.hunter.io/v2/domain-search",
                params={"domain": clean_domain, "limit": 3, "department": "hr", "api_key": api_key},
                timeout=10.0,
            )
            if resp.status_code != 200:
                self.ledger.record_telemetry(
                    run_id=run_id,
                    category="contact",
                    provider="hunter",
                    tool_or_route="domain_search",
                    status_class=f"http_{resp.status_code}",
                )
                return []
            emails = ((resp.json().get("data") or {}).get("emails") or [])[:3]
            now = utc_now_iso()
            expires = (datetime.now(timezone.utc) + timedelta(days=30)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            out: list[ContactChannel] = []
            for item in emails:
                value = str(item.get("value") or "").strip().lower()
                ver_status = str((item.get("verification") or {}).get("status") or "unknown").lower()
                # Reject accept_all or low-confidence inferred guesses
                if not value or ver_status not in {"valid"}:
                    continue
                out.append(
                    ContactChannel(
                        contact_id=f"ct-{stable_hash(company_id + value, 12)}",
                        company_id=company_id,
                        channel_type="hr_email",
                        channel_value=value,
                        provenance="vendor_found",
                        source_url=f"https://api.hunter.io/v2/domain-search?domain={clean_domain}",
                        checked_at=now,
                        expires_at=expires,
                        status="verified",
                    )
                )
            return out
        except Exception as exc:
            self.ledger.record_telemetry(
                run_id=run_id,
                category="contact",
                provider="hunter",
                tool_or_route="domain_search",
                status_class="error",
                fallback_reason=redact_secrets(str(exc))[:180],
            )
            return []
        finally:
            if owns_client:
                await client.aclose()
