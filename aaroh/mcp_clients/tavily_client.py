"""Tavily discovery client: vendor MCP stdio -> REST fallback -> fixture MCP."""
from __future__ import annotations

import os
import re
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from aaroh.mcp_clients.mcp_transport import call_stdio_mcp_batch
from aaroh.safety import is_public_http_url, redact_secrets
from aaroh.storage import AarohLedger

ALLOWED_TAVILY_TOOLS = {"tavily_search", "tavily_extract"}
EMAIL_OR_PHONE_RE = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\+?\d[\d\s\-]{8,}\d)")
PROJECT_ROOT = str(Path(__file__).resolve().parents[2])


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def validate_discovery_query(query: str) -> str:
    """Enforce privacy policy: only generic city + role search phrases leave the workspace."""
    cleaned = re.sub(r"\s+", " ", (query or "")).strip()
    if not cleaned or len(cleaned) > 250:
        raise ValueError("Discovery query must be between 1 and 250 characters.")
    if EMAIL_OR_PHONE_RE.search(cleaned):
        raise ValueError("Refusing to send contact or personal details to external discovery.")
    return cleaned


class TavilyClient:
    """Policy-enforced Tavily adapter supporting fixture MCP, vendor stdio MCP, and REST fallback."""

    def __init__(
        self,
        ledger: AarohLedger,
        *,
        monthly_credit_budget: int = 250,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.ledger = ledger
        self.monthly_credit_budget = monthly_credit_budget
        self.http_client = http_client

    async def search(
        self,
        queries: list[str],
        *,
        mode: str,
        run_id: str,
        max_results: int = 8,
    ) -> dict[str, Any]:
        validated = [validate_discovery_query(q) for q in queries[:10]]
        if not validated:
            return {"ok": True, "mode": mode, "results": [], "traces": []}

        if mode == "ats_only":
            return {"ok": True, "mode": "ats_only", "degraded": True, "results": [], "traces": []}

        if mode == "fixture":
            calls = [("tavily_search", {"query": q, "search_depth": "basic", "max_results": max_results, "country": "india"}) for q in validated]
            responses = await call_stdio_mcp_batch(
                command=sys.executable,
                args=["-m", "aaroh.mcp_servers.fixture_tavily_mcp"],
                env={"PYTHONPATH": PROJECT_ROOT},
                calls=calls,
                allowed_tools=ALLOWED_TAVILY_TOOLS,
            )
            merged: list[dict[str, Any]] = []
            traces: list[dict[str, Any]] = []
            for payload, trace in responses:
                merged.extend(payload.get("results", []))
                traces.append(trace)
                self.ledger.record_telemetry(
                    run_id=run_id,
                    category="mcp",
                    provider="fixture-tavily",
                    tool_or_route=trace["tool_name"],
                    duration_ms=trace["duration_ms"],
                    status_class="ok",
                    usage={"credits": 1, "fixture": True},
                    trace_id=trace["trace_id"],
                )
            return {"ok": True, "mode": "fixture", "results": merged, "traces": traces}

        api_key = os.getenv("TAVILY_API_KEY", "").strip()
        if not api_key:
            return {
                "ok": False,
                "mode": "ats_only",
                "degraded": True,
                "error": "TAVILY_API_KEY is not configured; falling back to ats_only mode.",
                "results": [],
                "traces": [],
            }

        period = _month_key()
        merged = []
        traces = []
        for q in validated:
            allowed, reason = self.ledger.reserve_quota(
                quota_key="tavily",
                period_key=period,
                units=1,
                budget_units=self.monthly_credit_budget,
                usd=0.0,
                budget_usd=0.0,
            )
            if not allowed:
                self.ledger.record_telemetry(
                    run_id=run_id,
                    category="mcp",
                    provider="tavily",
                    tool_or_route="tavily_search",
                    quota_group="tavily",
                    status_class="budget_exhausted",
                    fallback_reason=reason,
                )
                return {
                    "ok": False,
                    "degraded": True,
                    "error": f"Tavily budget gate: {reason}",
                    "results": merged,
                    "traces": traces,
                }

            # Try vendor MCP stdio first, then structured REST fallback sharing the same credit reservation.
            try:
                cmd_raw = os.getenv("AAROH_TAVILY_MCP_CMD", "npx -y tavily-mcp@0.2.10")
                parts = shlex.split(cmd_raw)
                res_list = await call_stdio_mcp_batch(
                    command=parts[0],
                    args=parts[1:],
                    env={"TAVILY_API_KEY": api_key},
                    calls=[("tavily_search", {"query": q, "search_depth": "basic", "max_results": max_results, "country": "india"})],
                    allowed_tools=ALLOWED_TAVILY_TOOLS,
                )
                payload, trace = res_list[0]
                merged.extend(payload.get("results", []))
                traces.append(trace)
                self.ledger.record_telemetry(
                    run_id=run_id,
                    category="mcp",
                    provider="tavily",
                    tool_or_route="tavily_search",
                    quota_group="tavily",
                    duration_ms=trace["duration_ms"],
                    status_class="ok",
                    usage={"credits": 1, "transport": "mcp_stdio"},
                    trace_id=trace["trace_id"],
                )
            except Exception as mcp_exc:
                rest_payload, rest_trace = await self._rest_search(q, api_key, max_results=max_results)
                if rest_payload.get("ok"):
                    merged.extend(rest_payload.get("results", []))
                    rest_trace["fallback_from_mcp"] = redact_secrets(str(mcp_exc))[:200]
                    traces.append(rest_trace)
                    self.ledger.record_telemetry(
                        run_id=run_id,
                        category="mcp",
                        provider="tavily",
                        tool_or_route="tavily_rest_search",
                        quota_group="tavily",
                        duration_ms=rest_trace["duration_ms"],
                        status_class="ok",
                        usage={"credits": 1, "transport": "rest"},
                        fallback_reason="mcp_unavailable",
                    )
                else:
                    self.ledger.reconcile_quota(quota_key="tavily", period_key=period, delta_units=-1)
                    self.ledger.record_telemetry(
                        run_id=run_id,
                        category="mcp",
                        provider="tavily",
                        tool_or_route="tavily_rest_search",
                        quota_group="tavily",
                        duration_ms=rest_trace.get("duration_ms", 0),
                        status_class="error",
                        fallback_reason=redact_secrets(str(rest_payload.get("error") or mcp_exc))[:200],
                    )
        return {"ok": True, "mode": "live", "results": merged, "traces": traces}

    async def extract_urls(self, urls: list[str], *, mode: str, run_id: str) -> dict[str, Any]:
        public_urls = [u for u in urls[:5] if is_public_http_url(u)]
        if not public_urls:
            return {"ok": True, "results": [], "traces": []}
        if mode == "fixture":
            res_list = await call_stdio_mcp_batch(
                command=sys.executable,
                args=["-m", "aaroh.mcp_servers.fixture_tavily_mcp"],
                env={"PYTHONPATH": PROJECT_ROOT},
                calls=[("tavily_extract", {"urls": public_urls})],
                allowed_tools=ALLOWED_TAVILY_TOOLS,
            )
            payload, trace = res_list[0]
            self.ledger.record_telemetry(
                run_id=run_id,
                category="mcp",
                provider="fixture-tavily",
                tool_or_route=trace["tool_name"],
                duration_ms=trace["duration_ms"],
                status_class="ok",
                usage={"credits": 1, "fixture": True},
                trace_id=trace["trace_id"],
            )
            return {"ok": True, "results": payload.get("results", []), "traces": [trace]}
        return {"ok": True, "results": [], "traces": []}

    async def _rest_search(self, query: str, api_key: str, *, max_results: int = 8) -> tuple[dict[str, Any], dict[str, Any]]:
        t0 = time.monotonic()
        owns_client = self.http_client is None
        client = self.http_client or httpx.AsyncClient()
        try:
            resp = await client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": max_results,
                    "country": "india",
                    "auto_parameters": False,
                },
                timeout=15.0,
            )
            ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code == 200:
                data = resp.json()
                return (
                    {"ok": True, "results": data.get("results", [])},
                    {"transport": "rest", "tool_name": "tavily_rest_search", "duration_ms": ms},
                )
            return (
                {"ok": False, "error": f"HTTP {resp.status_code}"},
                {"transport": "rest", "tool_name": "tavily_rest_search", "duration_ms": ms},
            )
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return (
                {"ok": False, "error": redact_secrets(str(exc))},
                {"transport": "rest", "tool_name": "tavily_rest_search", "duration_ms": ms},
            )
        finally:
            if owns_client:
                await client.aclose()
