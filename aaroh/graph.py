"""7-stage LangGraph orchestration workflow with durable SQLite checkpoints and replay."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from aaroh.ats_adapters import extract_career_page_evidence, parse_board
from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.fixtures import synthetic_employer_pages
from aaroh.llm_router import (
    ExtractedJobFields,
    QueryPlanOutput,
    TaskModelRouter,
    local_explanation_template,
    local_extract_job_fields,
    local_query_templates,
)
from aaroh.matching import MATCHER_VERSION, POLICY_VERSION, evaluate_posting, sort_ranked_jobs
from aaroh.mcp_clients.firecrawl_client import FirecrawlFallbackClient
from aaroh.mcp_clients.hunter_client import HunterReadOnlyClient
from aaroh.mcp_clients.mcp_transport import call_stdio_mcp_batch
from aaroh.mcp_clients.tavily_client import TavilyClient
from aaroh.models import (
    CompanyLead,
    ContactChannel,
    JobObservation,
    NormalizedPosting,
    ProfileInput,
    RunMode,
    RunRequest,
    RunSpec,
    utc_now_iso,
)
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, redact_secrets, safe_public_get, stable_hash
from aaroh.seeds import BENGALURU_DEFAULT_SEEDS, discover_boards_in_text, is_valid_scope, normalize_city_aliases
from aaroh.storage import AarohLedger

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
ALLOWED_ATS_TOOLS = {"list_public_postings", "get_public_posting"}


class AarohState(TypedDict, total=False):
    run_id: str
    mode: str
    cancelled: bool
    error: str | None
    spec: dict[str, Any]
    profile: dict[str, Any]
    profile_version: str
    queries: list[str]
    company_leads: list[dict[str, Any]]
    raw_postings: list[dict[str, Any]]
    normalized_postings: list[dict[str, Any]]
    ranked_summary: dict[str, Any]
    contacts_found: int
    providers_used: list[str]
    mcp_traces: list[dict[str, Any]]
    degraded: bool
    notes: list[str]


def build_aaroh_graph(
    ledger: AarohLedger,
    checkpointer: SqliteCheckpointSaver,
    *,
    router: TaskModelRouter | None = None,
    tavily: TavilyClient | None = None,
    firecrawl: FirecrawlFallbackClient | None = None,
    hunter: HunterReadOnlyClient | None = None,
) -> Any:
    """Compile the 7-stage LangGraph workflow backed by SQLite checkpoints."""
    model_router = router or TaskModelRouter(ledger)
    tavily_client = tavily or TavilyClient(ledger)
    firecrawl_client = firecrawl or FirecrawlFallbackClient(ledger)
    hunter_client = hunter or HunterReadOnlyClient(ledger)

    def _emit(run_id: str, stage: str, event_type: str, payload: dict[str, Any]) -> None:
        ledger.append_run_event(run_id, stage, event_type, payload)

    def _check_cancel(state: AarohState) -> bool:
        return ledger.is_cancel_requested(state["run_id"])

    async def scope_node(state: AarohState) -> AarohState:
        run_id = state["run_id"]
        if _check_cancel(state):
            return {"cancelled": True}
        saved_prof = ledger.get_profile()
        if not saved_prof:
            return {"cancelled": True, "error": "Save a reviewed profile before starting a run."}
        profile = ProfileInput(**saved_prof["profile"])
        spec_dict = state["spec"]
        cities, aliases = normalize_city_aliases(spec_dict.get("cities", []))
        if not is_valid_scope(cities, profile):
            return {"cancelled": True, "error": "Invalid scope: provide a valid city and résumé, target role, or skills."}
        spec_dict["cities"] = cities
        spec_dict["city_aliases"] = aliases
        _emit(run_id, "scope", "stage_completed", {"cities": cities, "mode": state["mode"], "lookback_days": spec_dict.get("lookback_days", 7)})
        return {
            "spec": spec_dict,
            "profile": profile.model_dump(),
            "profile_version": saved_prof["profile_version"],
            "providers_used": [],
            "mcp_traces": [],
            "notes": [],
            "degraded": False,
        }

    async def research_node(state: AarohState) -> AarohState:
        if state.get("cancelled") or _check_cancel(state):
            return {"cancelled": True}
        run_id = state["run_id"]
        spec = RunSpec(**state["spec"])
        profile = ProfileInput(**state["profile"])
        mode = spec.mode.value

        # Query planning via TaskModelRouter (generic city & role families only!)
        try:
            route_res = await model_router.route_task(
                task="query_planning",
                data_class="generic_city_and_role",
                payload={"cities": [redact_secrets(c) for c in spec.cities], "role_families": [redact_secrets(r) for r in spec.role_families[:4]]},
                schema_cls=QueryPlanOutput,
                fallback_fn=lambda: local_query_templates(spec.cities, spec.role_families),
                run_id=run_id,
                disable_live_providers=(mode == "fixture"),
            )
            queries = route_res["output"].queries
        except ValueError:
            queries = local_query_templates(spec.cities, spec.role_families).queries

        leads_by_domain: dict[str, CompanyLead] = {}
        # 1. Existing ledger companies + profile seed domains + boards
        for existing in ledger.list_companies():
            leads_by_domain[existing["domain"]] = CompanyLead(**existing)

        if mode == "fixture":
            for dom in profile.seed_domains or ["aster.example", "kaveri-compute.example", "narmada-agents.example", "deccan-ml.example"]:
                clean_d = extract_registrable_domain(dom)
                if clean_d and clean_d not in leads_by_domain:
                    leads_by_domain[clean_d] = CompanyLead(
                        company_id=f"co-{stable_hash(clean_d, 10)}",
                        name=clean_d.split(".")[0].replace("-", " ").title(),
                        domain=clean_d,
                        careers_url=f"https://{clean_d}/careers",
                        city_tags=spec.cities,
                        origin="fixture_seed",
                        source_url=f"https://{clean_d}/careers",
                        verified_at=utc_now_iso(),
                        status="approved",
                    )
        else:
            for s in BENGALURU_DEFAULT_SEEDS:
                d = s["domain"]
                if d not in leads_by_domain:
                    leads_by_domain[d] = CompanyLead(
                        company_id=f"co-{stable_hash(d, 10)}",
                        name=s["name"],
                        domain=d,
                        careers_url=s["careers_url"],
                        city_tags=s["cities"],
                        origin="curated_seed",
                        source_url=s["careers_url"],
                        board_keys=[s["board"]],
                        verified_at=utc_now_iso(),
                        status="approved",
                    )

        for b in profile.boards:
            try:
                pb = parse_board(b)
                dom = f"{pb['slug']}.example" if mode == "fixture" else f"{pb['slug']}.ats"
                if dom not in leads_by_domain:
                    leads_by_domain[dom] = CompanyLead(
                        company_id=f"co-{stable_hash(pb['slug'], 10)}",
                        name=pb["slug"].replace("-", " ").title(),
                        domain=dom,
                        city_tags=spec.cities,
                        origin="profile_board",
                        board_keys=[pb["key"]],
                        verified_at=utc_now_iso(),
                        status="approved",
                    )
                elif pb["key"] not in leads_by_domain[dom].board_keys:
                    leads_by_domain[dom].board_keys.append(pb["key"])
            except ValueError:
                pass

        providers_used = list(state.get("providers_used", []))
        traces = list(state.get("mcp_traces", []))
        notes = list(state.get("notes", []))
        degraded = bool(state.get("degraded", False))

        # 2. Tavily MCP search (or fixture MCP, or degraded ats_only)
        search_res = await tavily_client.search(queries[: spec.max_queries], mode=mode, run_id=run_id)
        if search_res.get("traces"):
            providers_used.append("fixture-tavily" if mode == "fixture" else "tavily")
            traces.extend(search_res["traces"])
        if search_res.get("degraded"):
            degraded = True
            notes.append(str(search_res.get("error") or "Discovery degraded to ats_only mode."))

        for hit in search_res.get("results", []):
            url = str(hit.get("url") or "").strip()
            if not is_public_http_url(url):
                continue
            dom = extract_registrable_domain(url)
            boards = discover_boards_in_text(f"{url} {hit.get('content', '')}")
            if dom and dom not in leads_by_domain:
                leads_by_domain[dom] = CompanyLead(
                    company_id=f"co-{stable_hash(dom, 10)}",
                    name=str(hit.get("title") or dom).split("—")[0].split("-")[0].strip()[:80],
                    domain=dom,
                    careers_url=canonicalize_url(url),
                    city_tags=spec.cities,
                    origin="tavily_discovery",
                    source_url=canonicalize_url(url),
                    board_keys=boards,
                    verified_at=utc_now_iso(),
                    status="approved" if boards or mode == "fixture" else "lead",
                )
            elif dom and boards:
                for bk in boards:
                    if bk not in leads_by_domain[dom].board_keys:
                        leads_by_domain[dom].board_keys.append(bk)

        for lead in leads_by_domain.values():
            ledger.upsert_company(lead)

        _emit(
            run_id,
            "research",
            "stage_completed",
            {"queries": len(queries), "companies": len(leads_by_domain), "degraded": degraded},
        )
        return {
            "queries": queries,
            "company_leads": [l.model_dump(mode="json") for l in leads_by_domain.values()],
            "providers_used": providers_used,
            "mcp_traces": traces,
            "notes": notes,
            "degraded": degraded,
        }

    async def crawl_verify_node(state: AarohState) -> AarohState:
        if state.get("cancelled") or _check_cancel(state):
            return {"cancelled": True}
        run_id = state["run_id"]
        spec = RunSpec(**state["spec"])
        mode = spec.mode.value
        leads = [CompanyLead(**c) for c in state.get("company_leads", [])]
        providers_used = list(state.get("providers_used", []))
        traces = list(state.get("mcp_traces", []))
        notes = list(state.get("notes", []))
        degraded = bool(state.get("degraded", False))

        # Gather distinct board keys
        board_to_company: dict[str, CompanyLead] = {}
        for lead in leads:
            for bk in lead.board_keys:
                board_to_company[bk] = lead

        raw_postings: list[dict[str, Any]] = []
        scan_seq = ledger.next_scan_seq()

        # 1. Call Aaroh ATS MCP server via real stdio JSON-RPC!
        if board_to_company:
            existing_sources = {s["source_id"]: s for s in ledger.list_sources()}
            calls = []
            ordered_boards = sorted(board_to_company.keys())
            for bk in ordered_boards:
                etag = (existing_sources.get(bk) or {}).get("etag")
                calls.append(("list_public_postings", {"board_id": bk, "etag": etag}))

            mcp_env = {"PYTHONPATH": PROJECT_ROOT, "AAROH_ATS_FIXTURE": "1" if mode == "fixture" else "0"}
            ats_results = await call_stdio_mcp_batch(
                command=sys.executable,
                args=["-m", "aaroh.mcp_servers.ats_mcp"],
                env=mcp_env,
                calls=calls,
                allowed_tools=ALLOWED_ATS_TOOLS,
            )
            providers_used.append("aaroh-ats")
            for bk, (payload, trace) in zip(ordered_boards, ats_results):
                traces.append(trace)
                lead = board_to_company[bk]
                ledger.record_telemetry(
                    run_id=run_id,
                    category="mcp",
                    provider="aaroh-ats",
                    tool_or_route=trace["tool_name"],
                    duration_ms=trace["duration_ms"],
                    status_class="ok" if payload.get("ok") else "error",
                    usage={"count": len(payload.get("postings", [])), "fixture": mode == "fixture"},
                    trace_id=trace["trace_id"],
                )
                pb = parse_board(bk)
                if payload.get("ok"):
                    if payload.get("not_modified"):
                        ledger.record_source_result(
                            source_id=bk,
                            company_id=lead.company_id,
                            provider=pb["provider"],
                            board_slug=pb["slug"],
                            kind="ats",
                            run_id=run_id,
                            scan_seq=scan_seq,
                            postings=None,
                            completeness="complete",
                            etag=payload.get("etag"),
                            last_modified=payload.get("last_modified"),
                        )
                    else:
                        postings = [NormalizedPosting(**p) for p in payload.get("postings", [])]
                        for p in postings:
                            p.company_id = lead.company_id
                            p.company_domain = lead.domain
                            raw_postings.append(p.model_dump(mode="json"))
                        ledger.record_source_result(
                            source_id=bk,
                            company_id=lead.company_id,
                            provider=pb["provider"],
                            board_slug=pb["slug"],
                            kind="ats",
                            run_id=run_id,
                            scan_seq=scan_seq,
                            postings=postings,
                            completeness=payload.get("completeness", "complete"),
                            etag=payload.get("etag"),
                            last_modified=payload.get("last_modified"),
                        )
                else:
                    degraded = True
                    err = str(payload.get("error") or "ATS fetch failed")
                    notes.append(f"{bk}: {err}")
                    ledger.record_source_result(
                        source_id=bk,
                        company_id=lead.company_id,
                        provider=pb["provider"],
                        board_slug=pb["slug"],
                        kind="ats",
                        run_id=run_id,
                        scan_seq=scan_seq,
                        postings=None,
                        completeness="partial",
                        error=err,
                    )

        # 2. Direct approved employer pages (JSON-LD & contacts) + Firecrawl fallback
        approved_domains = {l.domain for l in leads if l.status == "approved"}
        pages_checked = 0
        fixture_pages = synthetic_employer_pages() if mode == "fixture" else {}
        for lead in leads:
            if not lead.careers_url or pages_checked >= spec.max_crawl_pages:
                continue
            html_body = ""
            if mode == "fixture":
                html_body = fixture_pages.get(lead.careers_url, "")
                if not html_body and spec.enable_firecrawl_fallback:
                    fc = await firecrawl_client.scrape_approved_page(
                        lead.careers_url, allowed_domains=approved_domains, mode=mode, run_id=run_id
                    )
                    html_body = fc.get("html", "")
                elif html_body and not lead.board_keys and spec.enable_firecrawl_fallback:
                    fc = await firecrawl_client.scrape_approved_page(
                        lead.careers_url, allowed_domains=approved_domains, mode=mode, run_id=run_id
                    )
                    if fc.get("ok"):
                        providers_used.append("firecrawl")
                        html_body = fc.get("html", html_body)
            elif lead.status == "approved" and not lead.board_keys:
                if spec.enable_firecrawl_fallback:
                    fc = await firecrawl_client.scrape_approved_page(
                        lead.careers_url, allowed_domains=approved_domains, mode=mode, run_id=run_id
                    )
                    if fc.get("ok"):
                        providers_used.append("firecrawl")
                        html_body = fc.get("html", "")
                if not html_body:
                    try:
                        import httpx
                        async with httpx.AsyncClient(trust_env=False) as http:
                            resp = await safe_public_get(http, lead.careers_url, timeout=10.0)
                            if resp.status_code == 200:
                                html_body = resp.text
                    except Exception:
                        pass

            if html_body:
                pages_checked += 1
                extracted = extract_career_page_evidence(
                    html_body,
                    lead.careers_url,
                    company_id=lead.company_id,
                    company_name=lead.name,
                    is_synthetic=(mode == "fixture"),
                )
                if extracted["contacts"]:
                    ledger.save_contacts(extracted["contacts"])
                # 1-hop follow-up for contact pages
                for curl in extracted["contact_urls"][:1]:
                    c_html = fixture_pages.get(curl, "") if mode == "fixture" else ""
                    if c_html:
                        c_ext = extract_career_page_evidence(
                            c_html, curl, company_id=lead.company_id, company_name=lead.name, is_synthetic=(mode == "fixture")
                        )
                        if c_ext["contacts"]:
                            ledger.save_contacts(c_ext["contacts"])
                if extracted["postings"]:
                    web_src = f"web:{lead.domain}"
                    ledger.record_source_result(
                        source_id=web_src,
                        company_id=lead.company_id,
                        provider="employer_jsonld",
                        board_slug=lead.domain,
                        kind="careers_page",
                        run_id=run_id,
                        scan_seq=scan_seq,
                        postings=extracted["postings"],
                        completeness="complete",
                    )
                    for p in extracted["postings"]:
                        raw_postings.append(p.model_dump(mode="json"))

        _emit(
            run_id,
            "crawl_verify",
            "stage_completed",
            {"boards_checked": len(board_to_company), "raw_postings": len(raw_postings), "pages_checked": pages_checked},
        )
        return {
            "raw_postings": raw_postings,
            "providers_used": list(dict.fromkeys(providers_used)),
            "mcp_traces": traces,
            "notes": notes,
            "degraded": degraded,
        }

    async def normalize_node(state: AarohState) -> AarohState:
        if state.get("cancelled") or _check_cancel(state):
            return {"cancelled": True}
        run_id = state["run_id"]
        raw = [NormalizedPosting(**p) for p in state.get("raw_postings", [])]

        # Canonical consolidation + ambiguous similarity review queue
        by_canonical: dict[str, NormalizedPosting] = {}
        seen_title_company: dict[tuple[str, str], str] = {}
        for p in raw:
            if p.job_id in by_canonical:
                # Consolidate multi-source evidence onto canonical job
                existing = by_canonical[p.job_id]
                existing.quotes = (existing.quotes + p.quotes)[:10]
            else:
                by_canonical[p.job_id] = p
                key_tc = (p.company.strip().lower(), p.title.strip().lower())
                if key_tc in seen_title_company and seen_title_company[key_tc] != p.job_id:
                    # Distinct requisition with matching title -> keep separate & flag alias review candidate
                    ledger.record_alias(
                        alias_key=f"ambig:{p.job_id}",
                        canonical_job_id=seen_title_company[key_tc],
                        source_id=p.source_id,
                        source_url=p.source_url or p.official_apply_url,
                        status="review_candidate",
                        similarity_reason=f"Same employer and title as {seen_title_company[key_tc]} with distinct ID",
                    )
                else:
                    seen_title_company[key_tc] = p.job_id

            ledger.record_observation(
                JobObservation(
                    observation_id=f"obs-{stable_hash(run_id + p.job_id + p.source_id, 14)}",
                    job_id=p.job_id,
                    run_id=run_id,
                    source_id=p.source_id,
                    source_type="ats" if ":" in p.source_id and not p.source_id.startswith("web:") else "employer_page",
                    source_url=p.source_url or p.official_apply_url,
                    official_apply_url=p.official_apply_url,
                    checked_at=utc_now_iso(),
                    snapshot_completeness=p.snapshot_completeness,
                    posted_at=p.posted_at,
                    posted_at_precision=p.posted_at_precision,
                    quotes=p.quotes,
                )
            )

        _emit(run_id, "normalize", "stage_completed", {"canonical_postings": len(by_canonical)})
        return {"normalized_postings": [p.model_dump(mode="json") for p in by_canonical.values()]}

    async def rank_node(state: AarohState) -> AarohState:
        if state.get("cancelled") or _check_cancel(state):
            return {"cancelled": True}
        run_id = state["run_id"]
        spec = RunSpec(**state["spec"])
        profile = ProfileInput(**state["profile"])
        profile_ver = state["profile_version"]
        mode = spec.mode.value

        # Score all active postings currently in ledger (preserves imported & prior snapshots!)
        ledger_jobs = ledger.list_jobs_with_details()
        eligible_count = 0
        review_count = 0
        ineligible_count = 0

        for row in ledger_jobs:
            posting = NormalizedPosting(
                job_id=row["job_id"],
                source_id=row["source_id"],
                company_id=row["company_id"],
                company=row["company"],
                company_domain=row["company_domain"],
                title=row["title"],
                location=row["location"],
                work_mode=row["work_mode"],
                remote_scope=row["remote_scope"],
                description=row["description"],
                official_apply_url=row["official_apply_url"],
                source_url=row["source_url"],
                requisition_id=row["requisition_id"],
                posted_at=row["posted_at"],
                posted_at_precision=row["posted_at_precision"],
                pay_min=row["pay_min"],
                pay_max=row["pay_max"],
                pay_currency=row["pay_currency"],
                pay_period=row["pay_period"],
                experience_min_years=row["experience_min_years"],
                experience_max_years=row["experience_max_years"],
                experience_raw=row["experience_raw"],
                listing_verification=row["listing_verification"],
                apply_url_verification=row["apply_url_verification"],
                snapshot_completeness=row["snapshot_completeness"],
                imported=row["imported"],
                is_synthetic=row["is_synthetic"],
                quotes=row.get("quotes") or [],
            )

            # Optional LLM field extraction if experience/work_mode missing on active posting
            if posting.experience_min_years is None and posting.description and row["active"]:
                try:
                    ext_res = await model_router.route_task(
                        task="public_job_field_extraction",
                        data_class="public_job_evidence",
                        payload={"title": redact_secrets(posting.title), "location": redact_secrets(posting.location), "description_excerpt": redact_secrets(posting.description[:1200])},
                        schema_cls=ExtractedJobFields,
                        fallback_fn=lambda p=posting: local_extract_job_fields(p.title, p.description, p.location),
                        run_id=run_id,
                        disable_live_providers=(mode == "fixture"),
                    )
                    ext = ext_res["output"]
                except ValueError:
                    ext = local_extract_job_fields(posting.title, posting.description, posting.location)
                if ext.confidence >= 0.7:
                    if posting.experience_min_years is None and ext.min_experience_years is not None:
                        posting.experience_min_years = ext.min_experience_years
                        posting.experience_max_years = ext.max_experience_years
                    if posting.work_mode == "unknown" and ext.work_mode != "unknown":
                        posting.work_mode = ext.work_mode

            breakdown = evaluate_posting(posting, profile)

            # Optional redacted explanation if explicitly opted in
            if profile.cloud_resume_explanation_opt_in and breakdown.eligibility.value == "eligible":
                try:
                    exp_task = await model_router.route_task(
                        task="candidate_explanation_with_explicit_opt_in",
                        data_class="redacted_candidate_evidence_with_opt_in",
                        payload={
                            "job_title": redact_secrets(posting.title),
                            "company": redact_secrets(posting.company),
                            "matched_skills": breakdown.matched_skills[:6],
                            "unknowns": breakdown.unknowns[:4],
                        },
                        schema_cls=ExplanationOutputPlaceholder(),
                        fallback_fn=lambda p=posting, b=breakdown: local_explanation_template(p.title, p.company, b.matched_skills, b.unknowns),
                        run_id=run_id,
                        cloud_resume_explanation_opt_in=True,
                        disable_live_providers=(mode == "fixture"),
                    )
                    breakdown.explanation = exp_task["output"].summary
                    breakdown.explanation_route = exp_task["route_alias"]
                except ValueError:
                    breakdown.explanation = local_explanation_template(posting.title, posting.company, breakdown.matched_skills, breakdown.unknowns).summary
                    breakdown.explanation_route = "local_evidence_templates"
            else:
                breakdown.explanation = local_explanation_template(
                    posting.title, posting.company, breakdown.matched_skills, breakdown.unknowns
                ).summary

            ledger.save_match(
                job_id=posting.job_id,
                content_hash=row["content_hash"],
                profile_version=profile_ver,
                policy_version=POLICY_VERSION,
                matcher_version=MATCHER_VERSION,
                breakdown=breakdown,
            )
            if breakdown.eligibility.value == "eligible":
                eligible_count += 1
            elif breakdown.eligibility.value == "review_needed":
                review_count += 1
            else:
                ineligible_count += 1

        summary = {"eligible": eligible_count, "review_needed": review_count, "ineligible": ineligible_count}
        _emit(run_id, "rank", "stage_completed", summary)
        return {"ranked_summary": summary}

    async def contact_node(state: AarohState) -> AarohState:
        if state.get("cancelled") or _check_cancel(state):
            return {"cancelled": True}
        run_id = state["run_id"]
        spec = RunSpec(**state["spec"])
        added = 0
        if spec.enable_hunter_enrichment:
            leads = [CompanyLead(**c) for c in state.get("company_leads", [])]
            for lead in leads[:5]:
                channels = await hunter_client.lookup_company_contacts(
                    company_id=lead.company_id,
                    domain=lead.domain,
                    mode=spec.mode.value,
                    run_id=run_id,
                    enabled=True,
                )
                if channels:
                    ledger.save_contacts(channels)
                    added += len(channels)
        _emit(run_id, "contacts", "stage_completed", {"hunter_added": added, "total_contacts": len(ledger.list_contacts())})
        return {"contacts_found": len(ledger.list_contacts())}

    async def publish_node(state: AarohState) -> AarohState:
        run_id = state["run_id"]
        spec = RunSpec(**state["spec"])
        cancelled = bool(state.get("cancelled") or _check_cancel(state))
        all_jobs = sort_ranked_jobs(ledger.list_jobs_with_details())
        verified_open = sum(1 for j in all_jobs if j.get("listing_verification") == "verified_open" and j.get("active"))
        status = "cancelled" if cancelled else ("partial" if state.get("degraded") else "completed")
        next_due = (datetime.now(timezone.utc) + timedelta(hours=8)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        summary = {
            "run_id": run_id,
            "mode": spec.mode.value,
            "companies_checked": len(state.get("company_leads", [])),
            "verified_open": verified_open,
            "ranked_summary": state.get("ranked_summary", {}),
            "contacts_found": state.get("contacts_found", 0),
            "providers_used": list(dict.fromkeys(state.get("providers_used", []))),
            "mcp_traces": state.get("mcp_traces", []),
            "notes": state.get("notes", []),
            "error": state.get("error"),
        }
        ledger.complete_run(run_id, status=status, summary=summary, next_due_at=next_due, error=state.get("error"))
        _emit(run_id, "publish", "run_finished", {"status": status, "summary": summary})
        return state

    def _route_after_node(next_node: str):
        def _decide(state: AarohState) -> str:
            return "publish" if state.get("cancelled") else next_node
        return _decide

    builder = StateGraph(AarohState)
    builder.add_node("scope", scope_node)
    builder.add_node("research", research_node)
    builder.add_node("crawl_verify", crawl_verify_node)
    builder.add_node("normalize", normalize_node)
    builder.add_node("rank", rank_node)
    builder.add_node("contacts", contact_node)
    builder.add_node("publish", publish_node)

    builder.add_edge(START, "scope")
    builder.add_conditional_edges("scope", _route_after_node("research"), {"research": "research", "publish": "publish"})
    builder.add_conditional_edges("research", _route_after_node("crawl_verify"), {"crawl_verify": "crawl_verify", "publish": "publish"})
    builder.add_conditional_edges("crawl_verify", _route_after_node("normalize"), {"normalize": "normalize", "publish": "publish"})
    builder.add_conditional_edges("normalize", _route_after_node("rank"), {"rank": "rank", "publish": "publish"})
    builder.add_conditional_edges("rank", _route_after_node("contacts"), {"contacts": "contacts", "publish": "publish"})
    builder.add_edge("contacts", "publish")
    builder.add_edge("publish", END)

    return builder.compile(checkpointer=checkpointer)


def ExplanationOutputPlaceholder():
    from aaroh.llm_router import ExplanationOutput
    return ExplanationOutput


def create_run_record(ledger: AarohLedger, request: RunRequest) -> dict[str, Any]:
    """Validate profile and create an idempotent queued run row."""
    prof = ledger.get_profile()
    if not prof:
        raise ValueError("Save a candidate profile before starting a run.")
    p = ProfileInput(**prof["profile"])
    cities, aliases = normalize_city_aliases(request.cities or p.locations)
    roles = request.roles or p.roles or ["AI Engineer", "Generative AI Engineer"]
    run_id = f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    spec = RunSpec(
        run_id=run_id,
        mode=request.mode,
        cities=cities,
        city_aliases=aliases,
        role_families=roles,
        lookback_days=request.lookback_days,
        priority_hours=request.priority_hours,
        include_india_remote=request.include_india_remote,
        profile_version=prof["profile_version"],
        policy_version=POLICY_VERSION,
        matcher_version=MATCHER_VERSION,
        enable_firecrawl_fallback=request.enable_firecrawl_fallback,
        enable_hunter_enrichment=request.enable_hunter_enrichment,
        started_at=utc_now_iso(),
    )
    return ledger.create_or_get_run(
        run_id=run_id,
        mode=request.mode.value,
        spec_json=spec.model_dump_json(),
        idempotency_key=request.idempotency_key,
    )


async def execute_run(
    ledger: AarohLedger,
    checkpointer: SqliteCheckpointSaver,
    run_id: str,
    *,
    worker_id: str = "in-process",
    router: TaskModelRouter | None = None,
    tavily: TavilyClient | None = None,
    firecrawl: FirecrawlFallbackClient | None = None,
    hunter: HunterReadOnlyClient | None = None,
) -> dict[str, Any]:
    """Claim/execute a run through LangGraph with durable checkpointing."""
    run = ledger.get_run(run_id)
    if not run:
        raise KeyError(f"Run not found: {run_id}")
    if run["status"] == "cancelled":
        return run

    graph = build_aaroh_graph(
        ledger,
        checkpointer,
        router=router,
        tavily=tavily,
        firecrawl=firecrawl,
        hunter=hunter,
    )
    config = {"configurable": {"thread_id": run_id}}
    ledger.append_run_event(run_id, "worker", "run_started", {"worker_id": worker_id})
    try:
        await graph.ainvoke(
            {"run_id": run_id, "mode": run["mode"], "spec": run["spec"]},
            config=config,
        )
    except Exception as exc:
        safe_err = redact_secrets(str(exc))
        ledger.complete_run(run_id, status="failed", summary={"error": safe_err}, error=safe_err)
        ledger.append_run_event(run_id, "worker", "run_failed", {"error": safe_err})
    return ledger.get_run(run_id) or run


async def resume_run(
    ledger: AarohLedger,
    checkpointer: SqliteCheckpointSaver,
    run_id: str,
) -> dict[str, Any]:
    """Resume a previously checkpointed LangGraph thread."""
    graph = build_aaroh_graph(ledger, checkpointer)
    config = {"configurable": {"thread_id": run_id}}
    existing_cp = await checkpointer.aget_tuple(config)
    if existing_cp is None:
        return await execute_run(ledger, checkpointer, run_id)
    await graph.ainvoke(None, config=config)
    return ledger.get_run(run_id) or {}
