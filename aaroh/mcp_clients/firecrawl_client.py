"""Firecrawl MCP fallback client with capability checks, URL allowlist, and quota bounds."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from aaroh.fixtures import synthetic_employer_pages
from aaroh.mcp_clients.mcp_transport import call_http_mcp_tool
from aaroh.safety import extract_registrable_domain, is_public_http_url, redact_secrets
from aaroh.storage import AarohLedger

ALLOWED_FIRECRAWL_TOOLS = {"firecrawl_search", "firecrawl_scrape", "firecrawl_crawl", "search", "scrape", "crawl"}


class FirecrawlFallbackClient:
    """Bounded crawl/scrape fallback for approved career pages lacking ATS feeds."""

    def __init__(
        self,
        ledger: AarohLedger,
        *,
        monthly_credit_budget: int = 250,
        max_pages_per_cycle: int = 25,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.ledger = ledger
        self.monthly_credit_budget = monthly_credit_budget
        self.max_pages_per_cycle = max_pages_per_cycle
        self.http_client = http_client
        self._seen_urls: set[str] = set()

    async def scrape_approved_page(
        self,
        url: str,
        *,
        allowed_domains: set[str],
        mode: str,
        run_id: str,
    ) -> dict[str, Any]:
        """Scrape one approved public employer careers page with duplicate suppression."""
        if not is_public_http_url(url, https_only=True):
            return {"ok": False, "error": "URL rejected by public HTTPS safety check."}
        domain = extract_registrable_domain(url)
        if domain not in allowed_domains:
            return {"ok": False, "error": f"Domain {domain} is not in approved company catalog."}
        if url in self._seen_urls or len(self._seen_urls) >= self.max_pages_per_cycle:
            return {"ok": False, "skipped": True, "error": "Duplicate URL or cycle page cap reached."}

        if mode == "fixture":
            pages = synthetic_employer_pages()
            if url in pages:
                self._seen_urls.add(url)
                self.ledger.record_telemetry(
                    run_id=run_id,
                    category="mcp",
                    provider="firecrawl",
                    tool_or_route="firecrawl_scrape",
                    status_class="ok",
                    usage={"credits": 1, "fixture": True},
                )
                return {"ok": True, "url": url, "html": pages[url], "transport": "fixture"}
            return {"ok": False, "error": "Page not in fixture."}

        api_key = os.getenv("FIRECRAWL_API_KEY", "").strip()
        if not api_key:
            return {"ok": False, "error": "FIRECRAWL_API_KEY is not configured."}

        period = datetime.now(timezone.utc).strftime("%Y-%m")
        allowed, reason = self.ledger.reserve_quota(
            quota_key="firecrawl",
            period_key=period,
            units=1,
            budget_units=self.monthly_credit_budget,
            usd=0.0,
            budget_usd=0.0,
        )
        if not allowed:
            return {"ok": False, "error": f"Firecrawl quota gate: {reason}"}

        self._seen_urls.add(url)
        endpoint = os.getenv("AAROH_FIRECRAWL_MCP_URL", "https://mcp.firecrawl.dev/v2/mcp")
        try:
            payload, trace = await call_http_mcp_tool(
                url=endpoint,
                headers={"Authorization": f"Bearer {api_key}"},
                tool_name="firecrawl_scrape",
                arguments={"url": url, "formats": ["html", "markdown"], "onlyMainContent": False},
                allowed_tools=ALLOWED_FIRECRAWL_TOOLS,
            )
            self.ledger.record_telemetry(
                run_id=run_id,
                category="mcp",
                provider="firecrawl",
                tool_or_route=trace["tool_name"],
                quota_group="firecrawl",
                duration_ms=trace["duration_ms"],
                status_class="ok",
                usage={"credits": 1, "transport": "streamable_http"},
                trace_id=trace["trace_id"],
            )
            return {
                "ok": True,
                "url": url,
                "html": payload.get("html") or payload.get("markdown") or "",
                "trace": trace,
            }
        except Exception as exc:
            # Fallback to Firecrawl REST scrape endpoint
            t0 = time.monotonic()
            owns_client = self.http_client is None
            client = self.http_client or httpx.AsyncClient()
            try:
                resp = await client.post(
                    "https://api.firecrawl.dev/v1/scrape",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"url": url, "formats": ["html", "markdown"]},
                    timeout=20.0,
                )
                ms = int((time.monotonic() - t0) * 1000)
                if resp.status_code == 200:
                    data = resp.json().get("data") or {}
                    self.ledger.record_telemetry(
                        run_id=run_id,
                        category="mcp",
                        provider="firecrawl",
                        tool_or_route="firecrawl_rest_scrape",
                        quota_group="firecrawl",
                        duration_ms=ms,
                        status_class="ok",
                        usage={"credits": 1, "transport": "rest"},
                        fallback_reason=redact_secrets(str(exc))[:180],
                    )
                    return {"ok": True, "url": url, "html": data.get("html") or data.get("markdown") or ""}
                self.ledger.reconcile_quota(quota_key="firecrawl", period_key=period, delta_units=-1)
                return {"ok": False, "error": f"Firecrawl REST HTTP {resp.status_code}"}
            except Exception as rest_exc:
                self.ledger.reconcile_quota(quota_key="firecrawl", period_key=period, delta_units=-1)
                return {"ok": False, "error": redact_secrets(str(rest_exc))}
            finally:
                if owns_client:
                    await client.aclose()
