# Aaroh — Job Discovery & Resume Matching

MCP-based job discovery and resume matching platform with 7-stage LangGraph orchestration, automated careers-page crawling, 4-factor selection scoring, and human-in-the-loop Playwright DOM form staging.

**Live Dashboard:** [https://autoapply-jobs.web.app](https://autoapply-jobs.web.app)

---

## System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & Control Surfaces"]
        MCPClient["MCP Client (IDE / Claude / Agent)"]
        WebUI["Firebase Hosting Dashboard\n(https://autoapply-jobs.web.app)"]
        FastAPI["FastAPI Server\n(main.py / aaroh/app.py)"]
    end

    subgraph MCP["MCP Layer"]
        FastMCP["AutoApply-MCP\n(mcp_server.py · FastMCP stdio)"]
        AtsMCP["aaroh-ats\n(aaroh/mcp_servers/ats_mcp.py · stdio)"]
        ShortlistMCP["aaroh-shortlist\n(aaroh/mcp_servers/shortlist_mcp.py · stdio / HTTP)"]
    end

    subgraph Graph["7-Stage LangGraph Workflow (aaroh/graph.py)"]
        S1["1. scope"] --> S2["2. research"]
        S2 --> S3["3. crawl_verify"]
        S3 --> S4["4. normalize"]
        S4 --> S5["5. rank"]
        S5 --> S6["6. contacts"]
        S6 --> S7["7. publish"]
    end

    subgraph External["External Discovery & Enrichment (aaroh/mcp_clients/)"]
        Tavily["TavilyClient\n(stdio MCP -> REST -> fixture)"]
        Firecrawl["FirecrawlFallbackClient\n(Streamable HTTP MCP -> REST)"]
        Hunter["HunterReadOnlyClient\n(Read-only domain search)"]
    end

    subgraph Storage["Durable State & Scoring"]
        SQLite["SQLite Ledger & Checkpoints\n(AarohLedger + SqliteCheckpointSaver)"]
        Scorer["4-Factor Selection Scorer\n(modules/selection_scorer.py & aaroh/matching.py)"]
    end

    subgraph Execution["Execution & Human Review Gate"]
        Applier["Agentic DOM Applier\n(aaroh/agentic_applier.py & modules/live_dom_applier.py)"]
        Chrome["Personal Chrome via CDP :9222\n(data-agent-id DOM + iframe traversal)"]
        Gate["Human Review Gate\n(ALLOW_AUTO_SUBMIT = False)"]
        Outreach["HR Outreach Drafter\n(modules/hr_outreach.py · DRY_RUN = true)"]
    end

    MCPClient --> FastMCP
    MCPClient --> ShortlistMCP
    WebUI --> FastAPI
    FastAPI --> Graph
    FastAPI --> Applier
    FastMCP --> Scorer
    FastMCP --> Applier
    FastMCP --> Outreach

    S2 --> Tavily
    S3 --> AtsMCP
    S3 --> Firecrawl
    S5 --> Scorer
    S6 --> Hunter
    Graph <--> SQLite

    Applier --> Chrome
    Chrome --> Gate
```

---

## MCP Servers & Client Architecture

### 1. `AutoApply-MCP` (`mcp_server.py`)
Initialized with `FastMCP(name="AutoApply-MCP")` and served over `stdio` (`mcp.run()`). It exposes 9 `@mcp.tool()` endpoints for external MCP hosts:

| Tool | Purpose |
| :--- | :--- |
| `search_linkedin_jobs` | Runs `python-jobspy` on LinkedIn + fresher hiring dorks, filters out 3+/Senior roles, scores, and persists to SQLite. |
| `search_all_job_portals` | Multi-portal discovery across LinkedIn, Indeed, Naukri, Foundit, and AICTE Govt portals. |
| `discover_jobs` | Primary scout orchestration (`JobSpy` + DuckDuckGo dorks) with scoring and persistence to `jobs_ledger`. |
| `get_top_ranked_jobs` | Queries SQLite `jobs_ledger` filtered by `min_score` (default `78.0`). |
| `score_job_against_resume` | Runs the 4-Factor Selection Probability Scorer against `config/candidate_profile.json`. |
| `run_live_dom_auto_apply` | Launches/attaches Chromium, traverses DOM + nested ATS iframes, fills fields, attaches resume, and pauses at the Human Review Gate. |
| `find_and_email_hr` | Discovers public/verified contacts and stages tailored cold outreach drafts (`DRY_RUN`-gated). |
| `get_pipeline_summary` | Returns aggregate counts of discovered jobs, high-odds matches, staged reviews, and outreach records. |
| `verify_database_links_freshness` | Audits stored job URLs concurrently (`batch_validate_jobs`) and purges closed/404/irrelevant listings. |

### 2. Internal Aaroh MCP Servers (`aaroh/mcp_servers/`)
- **`aaroh-ats` (`ats_mcp.py`)**: Read-only `MCPServer` over `stdio` exposing `list_public_postings` and `get_public_posting` for Greenhouse, Lever, Lever EU, and Ashby boards (`greenhouse:slug`, `lever:slug`, `ashby:slug`). Supports offline deterministic replay via `--fixture` or `AAROH_ATS_FIXTURE=1`.
- **`aaroh-shortlist` (`shortlist_mcp.py`)**: Candidate workspace `MCPServer` supporting both `stdio` and `streamable-http` (`--http`). Exposes `list_verified_matches`, `get_match_evidence`, `get_run_status`, `set_profile` (redacts raw resume text), `import_portal_jobs`, `set_application_status`, `preview_resume_mail_digest`, and `send_resume_mail_digest`.
- **`fixture-tavily-mcp` (`fixture_tavily_mcp.py`)**: Offline `stdio` JSON-RPC replay server for `tavily_search` and `tavily_extract` used in `fixture` mode.

### 3. Policy-Enforced MCP Clients (`aaroh/mcp_clients/`)
All transport calls in `mcp_transport.py` (`call_stdio_mcp_tool`, `call_stdio_mcp_batch`, `call_http_mcp_tool`) enforce an explicit `allowed_tools` allowlist, per-call timeouts, and secret-redacted telemetry traces:
- **`TavilyClient` (`tavily_client.py`)**: Validates queries (`validate_discovery_query`, blocking emails/phones), enforces a monthly credit budget via `AarohLedger.reserve_quota`, and cascades `vendor stdio MCP (npx -y tavily-mcp@0.2.10)` -> `REST fallback` -> `fixture_tavily_mcp` (in `fixture` mode) -> `ats_only` degraded mode.
- **`FirecrawlFallbackClient` (`firecrawl_client.py`)**: Bounded scrape fallback for approved employer career domains lacking ATS feeds. Enforces public HTTPS + domain allowlists, duplicate suppression, and cycle page caps (`max_pages_per_cycle=25`), cascading `Streamable HTTP MCP (https://mcp.firecrawl.dev/v2/mcp)` -> `REST (/v1/scrape)`.
- **`HunterReadOnlyClient` (`hunter_client.py`)**: Disabled by default (`enable_hunter_enrichment=False`), capped at `weekly_cap=5`, strictly read-only (`domain-search`), and accepts only `valid` verified emails.

---

## 7-Stage LangGraph Orchestration (`aaroh/graph.py`)

`build_aaroh_graph(ledger, checkpointer)` compiles a `StateGraph(AarohState)` backed by `SqliteCheckpointSaver` (`thread_id = run_id`), enabling durable execution (`execute_run`), crash recovery (`resume_run`), and cooperative cancellation checks at every node:

1. **`scope`**: Loads the saved `ProfileInput` from `AarohLedger`, normalizes target cities and aliases (`normalize_city_aliases`), and validates run scope.
2. **`research`**: Plans generic city/role queries via `TaskModelRouter`, loads curated/profile ATS boards, runs `TavilyClient.search`, and persists `CompanyLead` records.
3. **`crawl_verify`**: Batch-invokes `aaroh-ats` (`list_public_postings`) over `stdio` JSON-RPC with ETag/Last-Modified conditional caching. For approved companies without ATS boards, falls back to `FirecrawlFallbackClient` or `safe_public_get` to extract JSON-LD postings and contact channels.
4. **`normalize`**: Deduplicates multi-source postings by canonical `job_id`, flags distinct requisitions sharing `(company, title)` as `review_candidate` aliases, and records `JobObservation` provenance rows.
5. **`rank`**: Evaluates all active ledger postings via `aaroh.matching.evaluate_posting` (with optional `TaskModelRouter` field extraction for missing experience/work mode and opt-in redacted explanations) and saves `MatchBreakdown`.
6. **`contacts`**: When `enable_hunter_enrichment` is enabled, runs `HunterReadOnlyClient.lookup_company_contacts` on up to 5 leads and stores verified channels.
7. **`publish`**: Tallies `verified_open` roles, records run status (`completed`, `partial`, or `cancelled`), schedules `next_due_at` (+8h), and emits the `run_finished` event.

---

## Agentic DOM Applier & Human Review Gate

`aaroh/agentic_applier.py` and `modules/live_dom_applier.py` automate multi-step ATS form filling without surrendering submission control:

- **CDP Browser Reuse**: Attaches to an existing personal Chrome session over CDP (`AUTOAPPLY_CDP_URL`, default `http://127.0.0.1:9222` using `chrome_profile`) or falls back to Playwright Chromium.
- **Security & Login Gate Detection**: Before touching inputs, `detect_security_or_login_gate` checks for CAPTCHAs or portal login walls and pauses (`needs_login_or_verification`) with a viewport screenshot.
- **Frame-Aware DOM Distillation**: Injects `AGENTIC_DOM_DISTILLER_JS` into the main frame (`m-` prefix) and all nested ATS iframes (`f{idx}-` prefix), stamping deterministic `data-agent-id` attributes on interactive controls.
- **Grounded Answering**: Maps standard profile fields, skills CSV/tag inputs, and `config/Resume.pdf` uploads deterministically (`_match_deterministic_field` / `heuristic_step_decision`), and routes unseen screening questions through `TaskModelRouter` (`solve_unseen_questions_agentic`) with PII redaction and local project fallbacks.
- **Human Review Gate (`ALLOW_AUTO_SUBMIT = False`)**: Hard-coded `ALLOW_AUTO_SUBMIT = False` in both `aaroh/agentic_applier.py` and `modules/live_dom_applier.py` (`run_agentic_application` raises `RuntimeError` if ever enabled). After filling fields and capturing a screenshot under `db/live_snapshots/`, execution halts in `staged_for_review` / `needs_human_review` so the candidate physically clicks **Submit**.
- **Outreach Safety Gate**: `modules/hr_outreach.py` defaults to `DRY_RUN=true`, logging `DRAFT` records to SQLite unless explicitly set to `false` with valid Gmail SMTP credentials.

---

## 4-Factor Selection Probability Scorer

`score_job_against_resume` (`mcp_server.py`) and `modules/selection_scorer.py` evaluate postings against `config/candidate_profile.json` across four weighted dimensions:

| Factor | Target Weight | Scoring Behavior |
| :--- | :--- | :--- |
| **Tech Stack Overlap** | **40%** | Matches JD keywords/aliases against candidate `core_skills` and `portfolio_projects`; zero matched skills enforces a `0.0` total score invariant. |
| **Experience Fit** | **30%** | Rewards 0–1 yr / fresher / intern / graduate roles (`eligibility` gate rejects senior/lead/3+ yr traps). |
| **Posting Freshness** | **15%** | Scores recency (`freshness_points`) to prioritize active requisitions. |
| **ATS Friction** | **15%** | Scores application friction by ATS host (e.g., Lever / Greenhouse / Ashby `14.0`, generic `11.0`, Workday `8.5`). |

*(Note: `modules/selection_scorer.py` implements the deterministic 100-point breakdown (`stack_overlap_score` 0–30, `experience_fit_score` 0–25, `freshness_score` 0–30, `friction_score` 0–15) and calls `query_multi_provider_llm` (Groq / InceptionLabs) for 2-sentence project-grounded pitches on `READY_TO_APPLY` roles; `aaroh/matching.py` provides an additional evidence-based 100-point matcher for LangGraph runs.)*

---

## Tech Stack

- **Backend & APIs**: Python 3.12, FastAPI, Uvicorn, Pydantic v2, Jinja2, SSE (`sse-starlette`)
- **Orchestration & Protocols**: LangGraph (`langgraph`, `langchain-core`), `fastmcp`, `mcp` SDK (`stdio` & `streamable-http`)
- **Storage**: SQLAlchemy 2.0 + SQLite (`AarohLedger`, `SqliteCheckpointSaver`, `jobs_ledger.sqlite`)
- **Browser & Discovery**: Playwright (Chromium CDP), `python-jobspy`, `httpx`, `duckduckgo-search` / `ddgs`
- **Frontend & Hosting**: Static HTML/CSS/JS (`templates/`, `static/`), Firebase Hosting & Firestore (`firebase_deploy/firebase.json`)
- **Testing**: `pytest`

---

## Repository Layout

```text
Job_MCP/
├── main.py                     # FastAPI dashboard, scheduler, SSE sessions & sync bridge
├── mcp_server.py               # FastMCP server (AutoApply-MCP) exposing 9 MCP tools
├── requirements.txt            # Python dependencies
├── pytest.ini                  # Pytest configuration (testpaths = tests)
├── .env.example                # Environment variable template
├── aaroh/                      # LangGraph research & agentic apply engine
│   ├── app.py                  # Aaroh FastAPI app & HTTP/MCP mountpoints
│   ├── graph.py                # 7-stage LangGraph workflow & checkpointer wiring
│   ├── agentic_applier.py      # CDP Playwright form crawler + Human Review Gate
│   ├── matching.py             # Eligibility gating & 100-pt evidence matcher
│   ├── checkpointer.py         # SQLite LangGraph checkpoint saver
│   ├── storage.py              # AarohLedger SQLite persistence
│   ├── mcp_servers/            # ats_mcp.py, shortlist_mcp.py, fixture_tavily_mcp.py
│   ├── mcp_clients/            # mcp_transport.py, tavily_client.py, firecrawl_client.py, hunter_client.py
│   └── web/                    # Aaroh web UI assets
├── modules/                    # Core pipeline modules
│   ├── selection_scorer.py     # 4-factor deterministic scorer + multi-provider pitch LLM
│   ├── live_dom_applier.py     # Live Chrome DOM applier (ALLOW_AUTO_SUBMIT=False)
│   ├── hr_outreach.py          # DRY_RUN-gated HR email drafter & Gmail SSL sender
│   ├── job_scout.py            # Multi-portal job discovery pipeline
│   └── ...                     # Policy, verification, Telegram bot, Firestore sync
├── db/                         # SQLAlchemy models & runtime SQLite databases
├── templates/ & static/        # FastAPI Jinja2 templates & dashboard assets
├── firebase_deploy/            # Firebase Hosting & Firestore config (autoapply-jobs)
├── scripts/                    # Operational scouts, audits, and VM sync scripts
└── tests/                      # Unit & integration test suites (incl. tests/aaroh/)
```

---

## Quick Start

### 1. Environment & Dependencies
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

### 2. Run the FastAPI Server
```bash
# Main AutoApply-MCP dashboard & API (default port 8080)
python main.py

# Or Aaroh research & agentic-apply API
uvicorn aaroh.app:app --host 0.0.0.0 --port 8000
```

### 3. Run the MCP Servers
```bash
# Primary FastMCP server (stdio)
python mcp_server.py

# Aaroh ATS MCP server (stdio; add --fixture for offline replay)
python -m aaroh.mcp_servers.ats_mcp

# Aaroh Shortlist MCP server (stdio, or --http for Streamable HTTP)
python -m aaroh.mcp_servers.shortlist_mcp
python -m aaroh.mcp_servers.shortlist_mcp --http
```

### 4. Run Tests
```bash
# Aaroh LangGraph, MCP, matching & agentic-apply test suite
pytest -q tests/aaroh/

# Full test suite
pytest -q
```
