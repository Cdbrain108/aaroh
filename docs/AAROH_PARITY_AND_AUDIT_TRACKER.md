# Aaroh Job Research MCP — Parity & Bottleneck Audit Tracker

**Initial Audit:** 2026-12-03  
**Post-Remediation Update:** 2026-12-03 (verified against swarm deliverables #11, #13, #14, and #20)  
**Scope:** Current workspace (`aaroh/`, `modules/`, `scripts/`, `config/`, `firebase_deploy/`, `db/`, `.env` key names only) compared against the original handoff archive (`Aaroh-Job-Research-MCP` Revision 2, 2026-12-01, `media_1796134450612_06a9912f.zip`).  
**Constraints:** Zero secret values printed; all files strictly `<800` lines.

---

## 1. Initial Idea vs. Current Status Matrix (Post-Remediation)

| Capability / Area | Target (Handoff Archive & Requirements) | Status | Verified Implementation & Remaining Environment Notes |
| --- | --- | --- | --- |
| **MCP Servers & Clients for Search / Crawl** | Dual MCP architecture: Tavily MCP + project-owned read-only ATS MCP + optional Firecrawl MCP fallback + Shortlist/Mail MCP (`reports/03-mcp-research.md`, `config/provider-plan.json`). | **Working** *(keys optional)* | - `aaroh/mcp_servers/ats_mcp.py` (`create_ats_mcp_server`: `list_public_postings`, `get_public_posting`), `aaroh/mcp_servers/shortlist_mcp.py` (`create_shortlist_mcp_server` incl. Mail MCP tools), `aaroh/mcp_servers/fixture_tavily_mcp.py` (`create_fixture_tavily_server`), and `aaroh/mail_mcp.py` (`create_mail_mcp_server`).<br>- `aaroh/graph.py` (`research_node`, `crawl_verify_node`) invokes `TavilyClient.search()`, `call_stdio_mcp_batch()` on `aaroh.mcp_servers.ats_mcp`, and `FirecrawlFallbackClient.scrape_approved_page()`.<br>- `aaroh/multi_source_crawler.py` now parses `config/target_companies.json` as a dict properly, wires `_fetch_ats_boards_via_mcp()` (`aaroh.mcp_servers.ats_mcp` stdio) and `_fetch_tavily_jobs()` (`TavilyClient`) into `crawl_all_sources()`, and passes `run_id` to `record_telemetry()`.<br>- `aaroh/career_crawl.py` (`crawl_site`, `crawl_html`) handles bounded HTML/JSON-LD site scans.<br>- **Env note:** Local `.env` does not set `TAVILY_API_KEY` or `FIRECRAWL_API_KEY`, so live Tavily calls degrade cleanly to `ats_only` + public feeds/RSS/DDG until keys are supplied. |
| **Continuous AI Job Crawling & Portal Appending** | Continuously run discovery (ATSs, public feeds, web search, legacy scouts), persist to ledger, recompute matches, and keep portal fed. | **Working** | - `aaroh/autorun.py` (`AutoRunSupervisor`, `autorun_background_loop`) schedules discovery cycles and 6-hour walk-in scouts, recomputes matches, and exports snapshots.<br>- Fixed `aaroh/legacy_actions.py` `jobs_limit=220` kwargs for `run_linkedin_quick_search` and `run_legacy_links_verification`.<br>- Manual portal import (`POST /jobs/import` in `aaroh/app.py`, `import_portal_jobs` in `aaroh/mcp_servers/shortlist_mcp.py`) verified. |
| **Resume Upload -> Rank/Sort -> Scheduled Email Digest via Mail MCP** | Upload résumé, rank/sort matching jobs against live ledgers, and send scheduled matched job digests via Mail MCP. | **Working** *(DRY_RUN gated)* | - **Résumé Match & Rank:** `POST /api/resume/match` (`aaroh/legacy_routes.py`), `match_uploaded_resume()` (`aaroh/resume_matcher.py`), `extract_resume_text()` (`aaroh/resume.py`), and `evaluate_posting()` / `sort_ranked_jobs()` (`aaroh/matching.py`), plus client fallback in `aaroh/web/resume-matcher.js`.<br>- **Mail MCP (`aaroh/mail_mcp.py`, 265 lines):** Added `create_mail_mcp_server` plus `preview_resume_mail_digest` and `send_resume_mail_digest` tools mounted in `aaroh/mcp_servers/shortlist_mcp.py` (`/mcp`).<br>- **Endpoints & Scheduler:** Added `GET/POST /api/mail-digest/config` and `POST /api/mail-digest/send-now` (JSON + multipart résumé upload), wired into `autorun_background_loop`, with UI cards on Dashboard & HR/Pipeline (`aaroh/web/index.html`, `aaroh/web/agentic-views.js`). Respects `DRY_RUN` / `GMAIL_SMTP_*` gate honestly (verified dry-run preview with 10 matched roles in Playwright). |
| **Agentic Auto-Apply Playwright Crawler & Comma-Separated Skills Filling** | Playwright crawler navigates ATS forms, answers profile & screening questions, fills comma-separated skills, attaches résumé, and pauses before final Submit (`ALLOW_AUTO_SUBMIT=False`). | **Working** | - Upgraded `aaroh/agentic_applier.py` (678 lines), `modules/live_dom_applier.py` (584 lines), `modules/staging_checks.py` (607 lines), and `tests/aaroh/test_agentic_skills_filling.py` (393 lines), enforcing `ALLOW_AUTO_SUBMIT = False`.<br>- **Comma-Separated Skills & Tag Inputs:** Added `format_skills_csv`, `ordered_skills_list`, `is_skills_field`, `is_tag_skill_element`, `normalize_skills_answer` in `modules/staging_checks.py`, wired into `_match_deterministic_field`, `solve_unseen_questions_agentic` (`QuestionAnswerItem` schema + `preferred_skills_csv`), and `heuristic_step_decision`; tag inputs fill cleanly via `fill_tags` + `verify_field`.<br>- **All Sections, Radios, Iframes & Telemetry:** Upgraded `AGENTIC_DOM_DISTILLER_JS` & `_FormHtmlParser` (table `th` columns, wrapped/preceding labels, hidden file inputs, `resolve_radio_groups`, `desired_choice_for_question`, `experience_option`), fixed `build_agentic_candidate_context` (`candidate` key), fixed `ledger.record_telemetry` kwargs, and added non-crashing Chrome CDP lock fallbacks.<br>- UI `#agenticResultBox` highlights `.section-pill` and `.skills-answer-highlight`. |
| **All Legacy Sections (9 Required Views)** | Verified jobs, walk-in drives, hiring news, remote India, international/visas, research/fellowships, govt/projects, 1099+ orgs, HR outreach. | **Working** | - Sidebar quick-views & tabs (`aaroh/web/index.html`, `aaroh/web/app.js`, `aaroh/web/legacy-views.js`) expose Verified Jobs (`v2` + `legacy`), Remote India, International & Visas, Research & Fellowships, Govt & Projects, Shortlisted, Applied, Walk-In Drives, Hiring News (`51` signals verified), 1,099+ Organizations + ATS Boards (`MASTER_1000_PLUS_AI_TECH_ORGANIZATIONS.csv`, `target_companies.json`), HR Outreach Drafts & Contacts, Research Chat & Site Scan, Profile & Portfolio, and Agentic Auto-Apply / MCP Quotas. |
| **Continuous Tavily Walk-In Drive Search (~6h Schedule)** | Continuous Tavily + web walk-in drive search running on a ~6-hour (`360m`) schedule and persisting drives. | **Working** | - Added `crawl_walkin_drives()` (`TavilyClient` + Google News RSS + DDG -> `walkin_drives` in `db/jobs_ledger.sqlite` + `walkin_scout` telemetry).<br>- Wired 6-hour schedule (`walkin_interval_minutes=360`, `walkin_last_run_at`, `walkin_next_run_at`, `walkin_last_status`, `walkin_last_summary`) into `AutoRunSupervisor`, `autorun_background_loop`, and `/api/autorun/status`, plus `POST /api/walkins/autorun-now` trigger and Walk-Ins 6h schedule UI bar (`aaroh/web/*`). |

---

## 2. Database & 20–30s Load Lag Investigation (Before vs. After)

### A. Configured & Active Databases (`.env`, `config/`, `aaroh/`, `modules/`)

| Backend | Configured / Present? | Verified Evidence |
| --- | --- | --- |
| **Supabase** | **No (Not used)** | Zero `SUPABASE_*` keys in `.env` / `.env.example`; zero imports/code references in `aaroh/`, `modules/`, `config/`, `scripts/`, or `firebase_deploy/`. |
| **SQLite (Primary Operational Store — Dual DBs)** | **Yes (Active)** | 1. **Aaroh v2 Ledger (`db/aaroh.sqlite`, ~2.97 MB):** `AarohLedger` (`aaroh/storage.py`) & `SqliteCheckpointSaver` (`aaroh/checkpointer.py`) — `236` jobs, `236` matches, `24` companies, `100` contacts, `12` sources, `10` runs.<br>2. **Legacy Ledger (`db/jobs_ledger.sqlite`, ~109.05 MB + 35.31 MB `-wal`):** `db/database.py` — `9,632` `jobs_ledger` rows, `39` `walkin_drives`, `47` `hr_outreach`, `17` `application_sessions`, `130` `dom_logs`. |
| **Firestore / Firebase Hosting** | **Partial (Hosting Active; Local SA Empty)** | `firebase_deploy/firebase.json` serves `release/`; `config/firebase-service-account.json` is `0` bytes; `export_firebase_aaroh_snapshot()` (`aaroh/legacy_actions.py`) exports `firebase_deploy/release/data/aaroh_snapshot.json` (`1.19 MB`) + `web/*`. |

### B. Lag Root Causes & Measured Before/After API Latencies

**Root causes identified in initial audit:**
1. Cold full-table `LIKE '%...%'` scan over 144 MB `jobs_ledger.sqlite` + WAL in `get_legacy_overview()` (**29,473.2 ms cold**).
2. Uncached synchronous Python TF-IDF / `compute_jd_similarity()` over 240 full JDs in `search_legacy_opportunities()` (**5,404.9–8,398.3 ms**).
3. Uncached `/api/public/feed` executing 5 heavy queries synchronously and sending **1.10 MB** uncompressed JSON (**8,720.7 ms warm**, >38s cold).
4. `get_hiring_news()` calling `discovery_projection()` to re-parse the **5.91 MB** `db/discovery_sources.json` on every request (**906.1–2,387.0 ms**).
5. Missing `GZipMiddleware`, missing SQLite indexes (`jobs`, `matches`, `runs`, `telemetry_events`), oversized 8 KB `description` + `quotes` payloads in `/jobs` (**694,818 bytes**), and frontend hosted serial 401 -> `/api/public/feed` waterfall (`aaroh/web/app.js`).

**Implemented fixes (#14 & #11):**
- Added `GZipMiddleware(minimum_size=500)`, SQLite indexes (`idx_jobs_active`, `idx_matches_score`, `idx_runs_started`, `idx_telemetry_id`), `AarohLedger.get_job_counts()`, `list_jobs_with_details_slim()` / `trim_job_for_list()` (full JDs kept in `/jobs/{id}/evidence`), versioned auto-invalidating cache (`write_tx` -> `invalidate_cache()`), stat/sidecar-cached legacy overview/walkins/opportunities/orgs/news, and single-roundtrip `v2_jobs` + `autorun` + `mail_digest` payloads in `/api/state` and `/api/public/feed`.
- Frontend (`aaroh/web/*`) added skeleton shimmer placeholders, `fadeSlideUp` stagger, pulsing live crawler dot, `<progress class="sim-progress">`, `.topbar` glassmorphism, `prefers-reduced-motion`, lazy chat-source loading, and direct `/api/public/feed` on hosted no-token origins.

| Endpoint / Operation | Before (Measured Pre-Fix) | After (`@backend` `bench_after.py`) | After (`@verifier` Live `:8090` + GZip) |
| --- | --- | --- | --- |
| `GET /api/public/feed` | **8,720.7 ms** warm (~9,984 ms in `bench_after` baseline; **1.10 MB**) | **250.7 ms** cold / **33.6 ms** warm | **38.7 ms** warm |
| `GET /api/state` | **140.0 ms** warm (~1,252.9 ms baseline; **29.5 s** if overview cold) | **233.8 ms** cold / **19.6 ms** warm | **312.5 ms** 1st / **383.7 ms** 2nd |
| `GET /jobs?limit=50..80` | **50.6 ms** (**694.8 KB** uncompressed) | **21.0 ms** warm (`limit=50`, 428 KB -> 192 KB + gzip) | **31.3 ms** warm (`limit=50`) |
| `GET /api/legacy/opportunities` | **5,404.9 ms** warm / **8,398.3 ms** cold | **18.7 ms** warm (was 3,009.9 ms) | **11.6 ms** warm |
| `GET /api/legacy/walkins` | **9.8–43.4 ms** (0 active drives) | **7.5 ms** cold / **8.4 ms** warm | **6.0 ms** warm |
| `GET /api/legacy/news` | **906.1–2,387.0 ms** (5.91 MB JSON parse) | Cached fast path | **31.7 ms** warm (`51` signals) |
| `GET /api/mail-digest/config` | *(Did not exist)* | **4.6 ms** cold / **4.3 ms** warm | **5.2 ms** warm |

---

## 3. End-to-End Verification Results (`#11`, `#13`, `#14`, `#20`)

- **Line Counts & CSP (`#20`):** All modified/new files in `aaroh/`, `modules/`, `aaroh/web/*`, `docs/`, and `tests/aaroh/` are strictly `<800` lines (max: `aaroh/web/app.js` 779, `aaroh/legacy_bridge.py` 770, `aaroh/graph.py` 767, `aaroh/web/styles.css` 756, `aaroh/app.py` 734). Zero inline `style=` or `on*=` attributes (`inlineHandlers: 0`), `Content-Security-Policy` header active, `ALLOW_AUTO_SUBMIT = False` & `DRY_RUN` gates verified.
- **Sequential Test Suites (`#20`):**
  - `node --check aaroh/web/*.js` -> **Passed** (0 errors across all 5 JS files)
  - `pytest tests/aaroh -v` (solo) -> **37 passed** in `174.81s`
  - `node --test tests/workspace.test.cjs tests/workspace_cloud.test.cjs tests/opportunities.test.cjs` -> **30 passed** in `5.19s` *(bare `node --test` walks vendored `career-ops/tests/`)*
  - `pytest --ignore=tests/aaroh -v` (solo) -> **181 passed, 4 skipped** (`Requires local Chromium`) in `28.36s`
- **Playwright Live UI Verification (`http://127.0.0.1:8090`, `#20`):**
  - `1440x900` Light/Dark & `390x844` Mobile: 80 job cards rendered (initial paint `3573.3ms`), animations & theme toggle verified, Mail Digest dry-run preview (`send_resume_mail_digest`, 10 matched roles), Legacy Remote India (`24` cards), Walk-Ins 6h Tavily bar & Hiring News (`51` signals), all 7 tabs `overflow=False`, `Console Errors: []`, `Page Errors: []`, `Failed HTTP Responses: []`.

---

## 4. Tracked Audit & Remediation Checklist

Legend: `[x]` Implemented & Verified, `[~]` Implemented with Env Key Pending

### Parity & Feature Deliverables
- [x] **ATS Read-Only MCP + Shortlist MCP (`aaroh/mcp_servers/ats_mcp.py`, `shortlist_mcp.py`):** Verified working over stdio & Streamable HTTP (`/mcp`).
- [~] **Live Tavily & Firecrawl API Keys (`.env`):** MCP clients & graceful `ats_only` fallback are implemented and tested; `.env` still lacks `TAVILY_API_KEY` / `FIRECRAWL_API_KEY` for live keyed Tavily/Firecrawl calls (and `config/firebase-service-account.json` is 0 bytes).
- [x] **True MCP Crawling in `aaroh/multi_source_crawler.py` & `target_companies.json` Dict Fix:** Fixed dict iteration bug (`config/target_companies.json`), wired `_fetch_ats_boards_via_mcp` and `_fetch_tavily_jobs` with `run_id` telemetry.
- [x] **Fix `aaroh/legacy_actions.py` (`job_limit` -> `jobs_limit`):** Fixed keyword mismatch in `run_linkedin_quick_search` and `run_legacy_links_verification`.
- [x] **Scheduled Resume-Matched Mail MCP Digest (`aaroh/mail_mcp.py`, `aaroh/mcp_servers/shortlist_mcp.py`, `aaroh/autorun.py`):** Implemented `preview_resume_mail_digest` & `send_resume_mail_digest`, `GET/POST /api/mail-digest/config`, `POST /api/mail-digest/send-now`, scheduled digest loop, and Dashboard/HR UI controls (`DRY_RUN`-safe).
- [x] **Continuous 6-Hour (`360m`) Tavily Walk-In Drive Search (`aaroh/autorun.py`, `aaroh/multi_source_crawler.py`, `modules/walkin_scout.py`):** Implemented `crawl_walkin_drives`, 6h schedule fields (`walkin_interval_minutes=360`, `walkin_last_run_at`, `walkin_next_run_at`), `POST /api/walkins/autorun-now`, and Walk-Ins UI schedule bar.
- [x] **Agentic Auto-Apply Playwright Telemetry, Comma-Separated Skills & Section Coverage (`aaroh/agentic_applier.py`, `modules/live_dom_applier.py`, `modules/staging_checks.py`):** Fixed `record_telemetry` kwargs, added `format_skills_csv` / `is_skills_field` / `fill_tags` / `resolve_radio_groups` / `experience_option`, CDP lock fallbacks, and `#agenticResultBox` UI highlighting (`ALLOW_AUTO_SUBMIT = False`).
- [x] **All Legacy Sections & Smooth Animated UI (`aaroh/web/*`):** Surfaced Verified Jobs, Remote India, International/Visas, Research/Fellowships, Govt/Projects, Shortlisted, Applied, Walk-In Drives, Hiring News, 1,099+ Orgs, HR Outreach, Research Chat, Profile, and Automation/MCP tabs with <800-line CSP-clean files.

### Performance & Verification Gates
- [x] **`GZipMiddleware`, Auto-Invalidating Cache, Slim List Payloads & SQLite Indexes (`aaroh/app.py`, `aaroh/storage.py`, `aaroh/legacy_bridge.py`, `aaroh/legacy_search.py`):** Warm API latencies reduced from `8.7–29.5s` down to `5.2–383.7 ms` (`<500 ms` across all endpoints).
- [x] **Frontend Single-Roundtrip Hydration & Skeleton Shimmer (`aaroh/web/app.js`, `styles.css`):** Eliminated hosted 401 -> `/api/public/feed` waterfall and added shimmer loading states.
- [x] **Full Sequential Test & Playwright Verification (`#20`):** `node --check` passed; `pytest tests/aaroh -v` **37/37** passed; `node --test tests/*.test.cjs` **30/30** passed; `pytest --ignore=tests/aaroh -v` **181 passed, 4 skipped**; Playwright Light/Dark/Mobile checks passed with 0 console/page/HTTP errors.
