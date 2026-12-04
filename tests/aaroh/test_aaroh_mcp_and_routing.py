"""Tests for real MCP stdio servers/clients, Tavily/Firecrawl/Hunter adapters, and LLM router."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

from aaroh.llm_router import QueryPlanOutput, TaskModelRouter, local_query_templates
from aaroh.mcp_clients.firecrawl_client import FirecrawlFallbackClient
from aaroh.mcp_clients.hunter_client import HunterReadOnlyClient
from aaroh.mcp_clients.mcp_transport import call_stdio_mcp_tool
from aaroh.mcp_clients.tavily_client import TavilyClient, validate_discovery_query
from aaroh.storage import AarohLedger

ROOT = str(Path(__file__).resolve().parents[2])


def test_real_mcp_stdio_ats_fixture_tavily_and_shortlist_servers(tmp_path):
    async def _run():
        # 1. Fixture Tavily MCP over stdio
        t_payload, t_trace = await call_stdio_mcp_tool(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.fixture_tavily_mcp"],
            env={"PYTHONPATH": ROOT},
            tool_name="tavily_search",
            arguments={"query": "Bengaluru startup associate AI engineer", "search_depth": "basic", "max_results": 5},
            allowed_tools={"tavily_search", "tavily_extract"},
        )
        assert t_trace["transport"] == "stdio"
        assert t_trace["server_name"] == "fixture-tavily-mcp"
        assert len(t_payload["results"]) >= 4

        # 2. Aaroh ATS MCP over stdio (Ashby should exclude isListed=False!)
        a_payload, a_trace = await call_stdio_mcp_tool(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.ats_mcp"],
            env={"PYTHONPATH": ROOT, "AAROH_ATS_FIXTURE": "1"},
            tool_name="list_public_postings",
            arguments={"board_id": "ashby:narmada-agents"},
            allowed_tools={"list_public_postings", "get_public_posting"},
        )
        assert a_trace["transport"] == "stdio"
        assert a_trace["server_name"] == "aaroh-ats"
        titles = [p["title"] for p in a_payload["postings"]]
        assert "Graduate Agentic AI Engineer" in titles
        assert "Unlisted Internal Requisition" not in titles

        # Single posting lookup
        single, _ = await call_stdio_mcp_tool(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.ats_mcp"],
            env={"PYTHONPATH": ROOT, "AAROH_ATS_FIXTURE": "1"},
            tool_name="get_public_posting",
            arguments={"board_id": "greenhouse:aster-ai", "posting_id": "1001"},
            allowed_tools={"list_public_postings", "get_public_posting"},
        )
        assert single["ok"] is True
        assert single["posting"]["title"] == "Associate AI Engineer"

        # 3. Tool allowlist rejects undeclared tool
        with pytest.raises(PermissionError, match="allowlist"):
            await call_stdio_mcp_tool(
                command=sys.executable,
                args=["-m", "aaroh.mcp_servers.ats_mcp"],
                env={"PYTHONPATH": ROOT, "AAROH_ATS_FIXTURE": "1"},
                tool_name="delete_everything",
                arguments={},
                allowed_tools={"list_public_postings"},
            )

        # 4. Shortlist MCP over stdio (profile write must redact resume_text)
        sl_db = str(tmp_path / "shortlist_mcp.sqlite")
        p_res, _ = await call_stdio_mcp_tool(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.shortlist_mcp"],
            env={"PYTHONPATH": ROOT, "AAROH_DB_PATH": sl_db},
            tool_name="set_profile",
            arguments={"resume_text": "Private resume secret sentence.", "roles": ["AI Engineer"], "skills": ["Python"]},
            allowed_tools={"set_profile", "list_verified_matches", "get_run_status"},
        )
        assert p_res["profile"]["has_resume"] is True
        assert "Private resume secret" not in json.dumps(p_res)

        m_res, _ = await call_stdio_mcp_tool(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.shortlist_mcp"],
            env={"PYTHONPATH": ROOT, "AAROH_DB_PATH": sl_db},
            tool_name="list_verified_matches",
            arguments={},
            allowed_tools={"list_verified_matches"},
        )
        assert m_res["matches"] == []

    asyncio.run(_run())


def test_tavily_privacy_budget_and_rest_fallback(monkeypatch):
    with pytest.raises(ValueError, match="Refusing"):
        validate_discovery_query("AI Engineer contact me at user@example.com")

    ledger = AarohLedger(":memory:")
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key-123")
    monkeypatch.setenv("AAROH_TAVILY_MCP_CMD", "nonexistent_tavily_mcp_binary_xyz")

    async def fake_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.tavily.com"
        body = json.loads(request.content)
        assert body["search_depth"] == "basic"
        assert body["auto_parameters"] is False
        return httpx.Response(200, json={"results": [{"title": "Live Hit", "url": "https://aster.example/careers", "content": "Hiring"}]})

    async def _run():
        client = TavilyClient(ledger, monthly_credit_budget=1, http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake_handler)))
        res1 = await client.search(["Bengaluru AI startup"], mode="live", run_id="r1")
        assert res1["ok"] is True
        assert len(res1["results"]) == 1
        assert res1["traces"][0]["transport"] == "rest"

        res2 = await client.search(["Bengaluru GenAI startup"], mode="live", run_id="r2")
        assert res2["ok"] is False
        assert res2["degraded"] is True

    try:
        asyncio.run(_run())
    finally:
        ledger.close()


def test_firecrawl_allowlist_and_hunter_caps(monkeypatch):
    ledger = AarohLedger(":memory:")
    fc = FirecrawlFallbackClient(ledger)

    async def _run():
        denied = await fc.scrape_approved_page("https://unapproved.example/careers", allowed_domains={"aster.example"}, mode="fixture", run_id="r1")
        assert denied["ok"] is False
        allowed = await fc.scrape_approved_page("https://deccan-ml.example/careers", allowed_domains={"deccan-ml.example"}, mode="fixture", run_id="r1")
        assert allowed["ok"] is True
        dup = await fc.scrape_approved_page("https://deccan-ml.example/careers", allowed_domains={"deccan-ml.example"}, mode="fixture", run_id="r1")
        assert dup.get("skipped") is True

        monkeypatch.setenv("HUNTER_API_KEY", "hunter-test-key")

        async def hunter_mock(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"data": {"emails": [
                {"value": "guess@example.org", "verification": {"status": "accept_all"}},
                {"value": "talent@example.org", "verification": {"status": "valid"}},
            ]}})

        hunter = HunterReadOnlyClient(ledger, weekly_cap=1, http_client=httpx.AsyncClient(transport=httpx.MockTransport(hunter_mock)))
        chans = await hunter.lookup_company_contacts(company_id="co-1", domain="example.org", mode="live", run_id="r1", enabled=True)
        assert len(chans) == 1
        assert chans[0].channel_value == "talent@example.org"
        assert chans[0].provenance == "vendor_found"

    try:
        asyncio.run(_run())
    finally:
        ledger.close()


def test_llm_router_privacy_shared_quota_401_invalid_json_and_cache(monkeypatch, tmp_path):
    ledger = AarohLedger(":memory:")
    plan_file = tmp_path / "routing.json"
    plan_file.write_text(json.dumps({
        "defaults": {"max_provider_attempts_per_task": 3, "model_task_deadline_seconds": 5, "max_model_tasks_in_flight": 2, "max_transient_retries_before_failover": 0},
        "deployments": [
            {"alias": "groq_key1", "provider": "groq", "endpoint": "https://api.groq.com/openai/v1", "api_key_env": "TEST_GROQ_1", "default_model": "llama-3.3-70b-versatile", "default_quota_group": "shared_groq", "allowed_data": ["generic_city_and_role"]},
            {"alias": "groq_key2", "provider": "groq", "endpoint": "https://api.groq.com/openai/v1", "api_key_env": "TEST_GROQ_2", "default_model": "llama-3.3-70b-versatile", "default_quota_group": "shared_groq", "allowed_data": ["generic_city_and_role"]},
            {"alias": "inception_bad_key", "provider": "inception", "endpoint": "https://api.inceptionlabs.ai/v1", "api_key_env": "TEST_INCEPTION", "default_model": "mercury-2", "default_quota_group": "inc_qg", "allowed_data": ["generic_city_and_role"]},
            {"alias": "openai_backup", "provider": "openai", "endpoint": "https://api.openai.com/v1", "api_key_env": "TEST_OPENAI", "default_model": "gpt-4o-mini", "default_quota_group": "openai_org", "allowed_data": ["generic_city_and_role", "redacted_candidate_evidence_with_opt_in"]},
        ],
        "task_routes": {
            "query_planning": ["groq_key1", "groq_key2", "openai_backup", "local_reviewed_templates"],
            "query_planning_auth_test": ["inception_bad_key", "local_reviewed_templates"],
            "candidate_explanation_with_explicit_opt_in": ["openai_backup", "local_evidence_templates"],
        },
        "limits": {"default_monthly_budget_usd": 5.0, "default_run_budget_usd": 0.25},
    }), encoding="utf-8")

    monkeypatch.setenv("TEST_GROQ_1", "gsk_1")
    monkeypatch.setenv("TEST_GROQ_2", "gsk_2")
    monkeypatch.setenv("TEST_INCEPTION", "inc_bad")
    monkeypatch.setenv("TEST_OPENAI", "sk_test")

    calls = []

    async def llm_mock(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(429, headers={"Retry-After": "120"}, json={"error": "rate_limit"})
        if request.url.host == "api.inceptionlabs.ai":
            return httpx.Response(401, json={"error": "unauthorized"})
        return httpx.Response(200, json={
            "id": "req-openai-1",
            "choices": [{"message": {"content": json.dumps({"queries": ["Bengaluru AI startup official careers"], "rationale": "LLM plan"})}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20},
        })

    async def _run():
        router = TaskModelRouter(ledger, plan_path=plan_file, http_client=httpx.AsyncClient(transport=httpx.MockTransport(llm_mock)))

        with pytest.raises(ValueError, match="excluded"):
            await router.route_task(
                task="query_planning", data_class="generic_city_and_role",
                payload={"raw_resume": "secret"}, schema_cls=QueryPlanOutput,
                fallback_fn=lambda: local_query_templates(["Bengaluru"], ["AI Engineer"]),
            )
        with pytest.raises(ValueError, match="opt-in"):
            await router.route_task(
                task="candidate_explanation_with_explicit_opt_in", data_class="redacted_candidate_evidence_with_opt_in",
                payload={"company": "Aster"}, schema_cls=QueryPlanOutput,
                fallback_fn=lambda: local_query_templates(["Bengaluru"], ["AI Engineer"]),
                cloud_resume_explanation_opt_in=False,
            )

        res = await router.route_task(
            task="query_planning", data_class="generic_city_and_role",
            payload={"cities": ["Bengaluru"], "role_families": ["AI Engineer"]},
            schema_cls=QueryPlanOutput,
            fallback_fn=lambda: local_query_templates(["Bengaluru"], ["AI Engineer"]),
            run_id="run-1",
        )
        assert res["route_alias"] == "openai_backup"
        assert calls == ["api.groq.com", "api.openai.com"]

        res_cached = await router.route_task(
            task="query_planning", data_class="generic_city_and_role",
            payload={"cities": ["Bengaluru"], "role_families": ["AI Engineer"]},
            schema_cls=QueryPlanOutput,
            fallback_fn=lambda: local_query_templates(["Bengaluru"], ["AI Engineer"]),
            run_id="run-2",
        )
        assert res_cached["cached"] is True
        assert len(calls) == 2

        # 401 disables lane and falls back deterministically
        res_401 = await router.route_task(
            task="query_planning_auth_test", data_class="generic_city_and_role",
            payload={"cities": ["Hyderabad"], "role_families": ["AI Engineer"]},
            schema_cls=QueryPlanOutput,
            fallback_fn=lambda: local_query_templates(["Hyderabad"], ["AI Engineer"]),
            run_id="run-3",
        )
        assert res_401["route_alias"] == "local_reviewed_templates"
        assert any(q["disabled_reason"] == "http_401" for q in ledger.list_quotas())

    try:
        asyncio.run(_run())
    finally:
        ledger.close()
