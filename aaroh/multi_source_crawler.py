"""Continuous multi-source AI job crawler across public feeds, ATS boards, org sites, and DuckDuckGo."""
from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from aaroh.ats_adapters import extract_experience_bounds, fetch_ats_board, normalize_work_mode, parse_board, strip_html
from aaroh.career_crawl import crawl_site
from aaroh.matching import MATCHER_VERSION, POLICY_VERSION, evaluate_posting
from aaroh.mcp_clients.mcp_transport import call_stdio_mcp_batch
from aaroh.mcp_clients.tavily_client import TavilyClient
from aaroh.models import (
    ApplyUrlVerificationStatus,
    ListingVerificationStatus,
    NormalizedPosting,
    ProfileInput,
    utc_now_iso,
)
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, safe_public_get, stable_hash
from aaroh.seeds import BENGALURU_DEFAULT_SEEDS
from aaroh.storage import AarohLedger

ROOT = Path(__file__).resolve().parents[1]
ORG_ROSTER_PATH = ROOT / "data" / "MASTER_1000_PLUS_AI_TECH_ORGANIZATIONS.csv"
TARGET_COMPANIES_PATH = ROOT / "config" / "target_companies.json"
ALLOWED_ATS_TOOLS = {"list_public_postings"}

AI_JOB_RE = re.compile(
    r"\b(ai|artificial intelligence|machine learning|ml|genai|generative ai|llm|rag|langgraph|"
    r"agentic|nlp|deep learning|data scientist|python|mlops|computer vision|pytorch|fastapi)\b",
    re.I,
)


def _normalize_remote_scope(loc: str, title: str, desc: str) -> str:
    txt = f"{loc} {title} {desc[:600]}".lower()
    if "remote" in txt and "india" in txt:
        return "india"
    if any(k in txt for k in ("worldwide", "anywhere", "global remote")):
        return "worldwide"
    return "unknown"


def _make_posting(
    *,
    source_id: str,
    company: str,
    title: str,
    location: str,
    url: str,
    description: str,
    posted_at: str | None = None,
    work_mode_hint: str = "",
) -> NormalizedPosting | None:
    if not title.strip() or not is_public_http_url(url) or not AI_JOB_RE.search(f"{title} {description[:800]}"):
        return None
    canon = canonicalize_url(url)
    dom = extract_registrable_domain(canon)
    clean_desc = strip_html(description)[:8000]
    exp_min, exp_max, exp_raw = extract_experience_bounds(f"{title}\n{clean_desc}")
    return NormalizedPosting(
        job_id=f"crawl:{stable_hash(canon, 18)}",
        source_id=source_id,
        company_id=f"co-{stable_hash((company or dom).lower(), 10)}",
        company=(company or dom or "Employer").strip()[:120],
        company_domain=dom,
        title=title.strip()[:200],
        location=location.strip()[:160],
        work_mode=normalize_work_mode(work_mode_hint, f"{location} {title}"),  # type: ignore[arg-type]
        remote_scope=_normalize_remote_scope(location, title, clean_desc),  # type: ignore[arg-type]
        experience_min_years=exp_min,
        experience_max_years=exp_max,
        experience_raw=exp_raw or "",
        description=clean_desc,
        official_apply_url=canon,
        source_url=canon,
        posted_at=posted_at,
        posted_at_precision="exact" if posted_at else "unknown",
        listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
        apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
        snapshot_completeness="complete" if len(clean_desc) >= 200 else "partial",
        imported=False,
    )


async def _fetch_public_feeds() -> list[NormalizedPosting]:
    out: list[NormalizedPosting] = []
    # 1. Arbeitnow
    try:
        r = await safe_public_get("https://www.arbeitnow.com/api/job-board-api", timeout=12.0)
        if r.status_code == 200:
            for item in (r.json().get("data") or [])[:80]:
                loc = str(item.get("location") or ("Remote" if item.get("remote") else ""))
                p = _make_posting(
                    source_id="feed:arbeitnow", company=str(item.get("company_name") or ""),
                    title=str(item.get("title") or ""), location=loc, url=str(item.get("url") or ""),
                    description=str(item.get("description") or ""), work_mode_hint="remote" if item.get("remote") else "",
                )
                if p:
                    out.append(p)
    except Exception:
        pass

    # 2. Remotive
    for cat in ("software-dev", "data"):
        try:
            r = await safe_public_get(f"https://remotive.com/api/remote-jobs?category={cat}&limit=50", timeout=12.0)
            if r.status_code == 200:
                for item in (r.json().get("jobs") or [])[:50]:
                    p = _make_posting(
                        source_id="feed:remotive", company=str(item.get("company_name") or ""),
                        title=str(item.get("title") or ""), location=str(item.get("candidate_required_location") or "Remote"),
                        url=str(item.get("url") or ""), description=str(item.get("description") or ""),
                        posted_at=item.get("publication_date"), work_mode_hint="remote",
                    )
                    if p:
                        out.append(p)
        except Exception:
            pass

    # 3. RemoteOK & Himalayas
    try:
        r = await safe_public_get("https://himalayas.app/jobs/api?limit=50", timeout=12.0)
        if r.status_code == 200:
            for item in (r.json().get("jobs") or [])[:50]:
                locs = item.get("locationRestrictions") or ["Remote"]
                p = _make_posting(
                    source_id="feed:himalayas", company=str(item.get("companyName") or ""),
                    title=str(item.get("title") or ""), location=", ".join(str(x) for x in locs[:3]),
                    url=str(item.get("applicationLink") or item.get("guid") or ""),
                    description=str(item.get("description") or ""), work_mode_hint="remote",
                )
                if p:
                    out.append(p)
    except Exception:
        pass
    return out


def _load_target_board_keys() -> list[str]:
    keys: list[str] = []
    if TARGET_COMPANIES_PATH.is_file():
        try:
            raw = json.loads(TARGET_COMPANIES_PATH.read_text(encoding="utf-8-sig"))
            entries = raw.get("target_ai_companies", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                if entry.get("board_key"):
                    keys.append(str(entry["board_key"]))
                elif entry.get("ats") and entry.get("board_token"):
                    keys.append(f"{str(entry['ats']).strip().lower()}:{str(entry['board_token']).strip()}")
        except (OSError, ValueError):
            pass
    for seed in BENGALURU_DEFAULT_SEEDS:
        if seed.get("board"):
            keys.append(str(seed["board"]))
    return keys


async def _fetch_ats_boards_via_mcp(board_keys: list[str], *, fixture: bool = False) -> list[tuple[str, dict[str, Any]]]:
    """Query ATS boards through the stdio aaroh.mcp_servers.ats_mcp server, falling back cleanly."""
    if not board_keys:
        return []
    calls = [("list_public_postings", {"board_id": bk}) for bk in board_keys]
    try:
        responses = await call_stdio_mcp_batch(
            command=sys.executable,
            args=["-m", "aaroh.mcp_servers.ats_mcp"],
            env={"PYTHONPATH": str(ROOT), "AAROH_ATS_FIXTURE": "1" if fixture else "0"},
            calls=calls,
            allowed_tools=ALLOWED_ATS_TOOLS,
            timeout_seconds=18.0,
        )
        return [(bk, payload) for bk, (payload, _trace) in zip(board_keys, responses)]
    except Exception:
        out: list[tuple[str, dict[str, Any]]] = []
        for bk in board_keys:
            try:
                out.append((bk, await fetch_ats_board(bk, fixture_mode=fixture)))
            except Exception:
                continue
        return out


async def _fetch_ddg_and_org_boards(cities: list[str]) -> list[NormalizedPosting]:
    out: list[NormalizedPosting] = []
    board_keys = _load_target_board_keys()

    career_sites: list[str] = []
    if ORG_ROSTER_PATH.is_file():
        try:
            with ORG_ROSTER_PATH.open(encoding="utf-8-sig", newline="") as f:
                for row in list(csv.DictReader(f))[:60]:
                    link = str(row.get("application_link") or "").strip()
                    if is_public_http_url(link):
                        try:
                            board_keys.append(parse_board(link)["key"])
                        except ValueError:
                            if len(career_sites) < 6:
                                career_sites.append(link)
        except OSError:
            pass

    selected_boards = list(dict.fromkeys(board_keys))[:18]
    for bk, res in await _fetch_ats_boards_via_mcp(selected_boards, fixture=False):
        for item in res.get("postings", [])[:25]:
            p = _make_posting(
                source_id=f"ats:{bk}", company=str(item.get("company") or bk.split(":", 1)[-1]),
                title=str(item.get("title") or ""), location=str(item.get("location") or ""),
                url=str(item.get("official_apply_url") or ""), description=str(item.get("description") or ""),
                posted_at=item.get("posted_at"), work_mode_hint=str(item.get("work_mode") or ""),
            )
            if p:
                out.append(p)

    for site_url in career_sites[:4]:
        try:
            crawled = await crawl_site(site_url)
            for item in crawled.get("postings", [])[:15]:
                p = _make_posting(
                    source_id="web:career_crawl", company=str(item.get("company") or ""),
                    title=str(item.get("title") or ""), location=str(item.get("location") or ""),
                    url=str(item.get("official_apply_url") or item.get("source_url") or ""),
                    description=str(item.get("description") or ""), posted_at=item.get("posted_at"),
                )
                if p:
                    out.append(p)
        except Exception:
            continue

    def _ddg_sync() -> list[dict[str, str]]:
        try:
            from ddgs import DDGS
            hits: list[dict[str, str]] = []
            city = cities[0] if cities else "Bengaluru"
            with DDGS() as ddgs:
                for q in (
                    f'site:jobs.lever.co OR site:jobs.ashbyhq.com OR site:job-boards.greenhouse.io "AI" "{city}"',
                    '"Generative AI" OR "LangGraph" fresher intern India careers',
                ):
                    for r in ddgs.text(q, max_results=6) or []:
                        hits.append(dict(r))
            return hits
        except Exception:
            return []

    ddg_hits = await asyncio.to_thread(_ddg_sync)
    for hit in ddg_hits:
        href = str(hit.get("href") or hit.get("url") or "").strip()
        p = _make_posting(
            source_id="web:ddg", company=extract_registrable_domain(href),
            title=str(hit.get("title") or ""), location=cities[0] if cities else "India",
            url=href, description=str(hit.get("body") or ""), posted_at=utc_now_iso(),
        )
        if p:
            out.append(p)
    return out


async def _fetch_tavily_jobs(ledger: AarohLedger, cities: list[str], *, mode: str = "live") -> tuple[list[NormalizedPosting], list[str]]:
    city = cities[0] if cities else "Bengaluru"
    queries = [
        f'Generative AI OR LLM Engineer fresher jobs {city} site:jobs.lever.co OR site:jobs.ashbyhq.com OR site:job-boards.greenhouse.io',
        f'AI Machine Learning Intern Associate careers {city} India',
    ]
    res = await TavilyClient(ledger).search(queries, mode=mode, run_id="autorun-crawler", max_results=6)
    posts: list[NormalizedPosting] = []
    for hit in res.get("results", []):
        href = str(hit.get("url") or "").strip()
        p = _make_posting(
            source_id="mcp:tavily",
            company=extract_registrable_domain(href),
            title=str(hit.get("title") or ""),
            location=city,
            url=href,
            description=str(hit.get("content") or ""),
            posted_at=utc_now_iso(),
        )
        if p:
            posts.append(p)
    tools = [str(t.get("tool_name") or "tavily_search") for t in res.get("traces", [])]
    return posts, tools


async def crawl_all_sources(ledger: AarohLedger, profile: ProfileInput, *, cities: list[str] | None = None, mode: str = "live") -> dict[str, Any]:
    """Run public feeds, ATS MCP boards, Tavily MCP search, career crawls, and DDG; persist & score."""
    target_cities = cities or profile.locations or ["Bengaluru", "Hyderabad"]
    feed_posts, board_posts, tavily_pack = await asyncio.gather(
        _fetch_public_feeds(),
        _fetch_ddg_and_org_boards(target_cities),
        _fetch_tavily_jobs(ledger, target_cities, mode=mode),
    )
    tavily_posts, tavily_tools = tavily_pack
    dedup: dict[str, NormalizedPosting] = {}
    for post in [*board_posts, *tavily_posts, *feed_posts]:
        dedup.setdefault(post.job_id, post)
    postings = list(dedup.values())
    if postings:
        ledger.upsert_jobs_direct(postings)
        prof_row = ledger.get_profile()
        p_ver = (prof_row or {}).get("profile_version") or stable_hash(profile.model_dump_json(), 16)
        entries: list[dict[str, Any]] = []
        for p in postings:
            bd = evaluate_posting(p, profile)
            c_hash = stable_hash(f"{p.title}|{p.location}|{p.description[:500]}", 20)
            entries.append({
                "job_id": p.job_id,
                "content_hash": c_hash,
                "profile_version": p_ver,
                "policy_version": POLICY_VERSION,
                "matcher_version": MATCHER_VERSION,
                "breakdown": bd,
            })
        ledger.save_matches_batch(entries)

    mcp_tools = ["list_public_postings", *tavily_tools]
    ledger.record_telemetry(
        run_id="autorun-crawler",
        category="mcp",
        provider="aaroh-crawler",
        tool_or_route="crawl_all_sources",
        status_class="ok",
        usage={"crawled_total": len(postings), "tavily_hits": len(tavily_posts), "mcp_tools": mcp_tools},
    )
    return {
        "crawled_total": len(postings),
        "feeds": len(feed_posts),
        "boards_and_web": len(board_posts),
        "tavily_jobs": len(tavily_posts),
        "mcp_tools_used": mcp_tools,
    }


async def crawl_walkin_drives(
    ledger: AarohLedger,
    *,
    legacy_path: Path,
    cities: list[str] | None = None,
    mode: str = "live",
) -> dict[str, Any]:
    """Run continuous Tavily + web/news walk-in drive search and persist into walkin_drives + v2 telemetry."""
    from modules.walkin_scout import event_from_announcement, init_walkin_table, upsert_walkin_events

    target_cities = [c.strip() for c in (cities or ["Bengaluru", "Hyderabad", "Pune"]) if c.strip()][:4] or ["Bengaluru"]
    queries = [
        f'("walk-in" OR "walkin" OR "off-campus" OR "hiring drive") ("AI" OR "Machine Learning" OR "Python") {c}'
        for c in target_cities[:3]
    ]
    tav_mode = "fixture" if mode == "fixture" else ("live" if os.getenv("TAVILY_API_KEY", "").strip() else "ats_only")
    tav_res = await TavilyClient(ledger).search(queries, mode=tav_mode, run_id="walkin-scout-6h", max_results=6)

    raw_hits: list[dict[str, str]] = []
    for item in tav_res.get("results", []):
        raw_hits.append({
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
            "text": str(item.get("content") or ""),
            "platform": "Tavily MCP",
        })

    if mode != "fixture":
        rss_q = '("walk-in" OR "off-campus" OR "hiring drive") ("AI" OR "Generative AI" OR "Python") India'
        rss_url = "https://news.google.com/rss/search?" + urlencode({"q": rss_q, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
        try:
            r = await safe_public_get(rss_url, timeout=10.0)
            if r.status_code == 200 and r.text:
                root_xml = ET.fromstring(r.text)
                for it in root_xml.findall(".//item")[:12]:
                    raw_hits.append({
                        "title": (it.findtext("title") or "").strip(),
                        "url": (it.findtext("link") or "").strip(),
                        "text": strip_html(it.findtext("description") or ""),
                        "platform": "Google News RSS",
                        "published_at": (it.findtext("pubDate") or "").strip(),
                    })
        except Exception:
            pass

        def _ddg_walkins() -> list[dict[str, str]]:
            try:
                from ddgs import DDGS
                found: list[dict[str, str]] = []
                with DDGS() as ddgs:
                    for r in ddgs.text(f'"walk-in" OR "off-campus" AI Python fresher hiring drive {target_cities[0]}', max_results=6) or []:
                        found.append({"title": str(r.get("title") or ""), "url": str(r.get("href") or r.get("url") or ""), "text": str(r.get("body") or ""), "platform": "DuckDuckGo Web"})
                return found
            except Exception:
                return []

        raw_hits.extend(await asyncio.to_thread(_ddg_walkins))

    events: list[dict[str, Any]] = []
    for hit in raw_hits:
        combined = f"{hit.get('title', '')}\n{hit.get('text', '')}"
        ev = event_from_announcement(
            combined,
            hit.get("url", ""),
            hit.get("platform", "Web"),
            published_at=hit.get("published_at") or utc_now_iso(),
        )
        if ev:
            if not ev.get("city") or ev.get("city") == "City not stated":
                matched_city = next((c for c in target_cities if c.lower() in combined.lower()), target_cities[0])
                ev["city"] = matched_city
            events.append(ev)

    upserted = 0
    if legacy_path.parent.exists():
        init_walkin_table(str(legacy_path))
        if events:
            upserted = await asyncio.to_thread(upsert_walkin_events, events, str(legacy_path))

    ledger.record_telemetry(
        run_id="walkin-scout-6h",
        category="walkin_scout",
        provider="tavily+web" if tav_res.get("ok") else "web+rss",
        tool_or_route="crawl_walkin_drives",
        status_class="ok",
        usage={"walkins_found": len(events), "upserted": upserted, "tavily_hits": len(tav_res.get("results", []))},
    )
    ledger.invalidate_cache()
    return {
        "status": "completed",
        "walkins_found": len(events),
        "upserted": upserted,
        "tavily_used": bool(tav_res.get("ok") and not tav_res.get("degraded")),
        "tavily_hits": len(tav_res.get("results", [])),
        "raw_hits": len(raw_hits),
        "cities": target_cities,
    }
