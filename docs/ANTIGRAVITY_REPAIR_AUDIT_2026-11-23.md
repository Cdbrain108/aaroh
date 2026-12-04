# Job_MCP repair audit — 23 November 2026

The project has working components, but loading, discovery, verification, application tracking and publication use different definitions of freshness and state. The next change should connect these components consistently. Another round of timeout tweaks alone will not finish the repair.

This is a code and local-data review, not confirmation of the deployed VM. Application source was not edited by this review. Audit scripts, fixtures and a source snapshot were written under `output/audit-2026-11-23/`.

Files were changing during the review. The reference snapshot was captured at **2026-11-23 04:59:04 UTC**. See `output/audit-2026-11-23/source-manifest.json`. Findings below describe that snapshot unless noted otherwise; Antigravity should check whether a finding has since been repaired before editing it.

## Structure and responsibilities

| Component | Current responsibility | Main files |
|---|---|---|
| Website | Lists, filters, details, saved/applied state, cloud snapshot fallback | `templates/index.html`, `static/workspace.js` |
| Dashboard API | SQLite projections, assessments, counts and actions | `modules/dashboard_api.py` |
| Authentication/profile | Remote API access and candidate information | `modules/workspace_auth.py`, `modules/candidate.py`, `main.py` |
| Ledger/ingestion | Persistent opportunities, identity and deduplication | `db/database.py`, `modules/ingest.py`, `modules/vacancy_identity.py` |
| Search collectors | Portals, employer boards, web and announcements | `modules/job_scout.py`, `modules/board_discovery.py`, `modules/evidence_discovery.py`, `modules/announcement_discovery.py`, `modules/workday_discovery.py` |
| Verification/matching | Actual posting checks, eligibility and employer policy | `modules/url_validator.py`, `modules/posting_verifier.py`, `modules/vacancy_contract.py`, `modules/opportunity_policy.py` |
| Walk-ins | Announcements, event evidence and expiry | `modules/walkin_scout.py` |
| Scheduler/health | Single worker, work windows and heartbeat | `modules/scout_service.py`, `modules/worker_health.py`, `modules/discovery_lock.py` |
| Cloud publication | JSON exports and Firebase Hosting deployment | `modules/dashboard_export.py`, `modules/snapshot_publication.py`, `firebase_deploy/firebase.json` |
| Applications | Approval, local Chrome staging and receipt handling | `modules/application_approval.py`, `modules/live_dom_applier.py`, `local_worker.py` |
| Production setup | Uvicorn, scout systemd units and Nginx | `config/*.service`, `deploy/job-scout.service`, `scripts/deploy_to_vm.sh`, `nginx_job_mcp.conf` |

Keep the existing Python 3.10 compatibility, SQLite WAL, instance-specific caches, actual posting checks and local Chrome approval/receipt protections. The Details and Applied buttons have been restored. A hosted snapshot-first branch has now been added to the website. These are useful repairs, not items to reverse.

## Findings in priority order

**1. P0 — The dashboard cache can remain stale indefinitely.**

`DashboardStore.get_db_version()` opens a new SQLite connection for every `PRAGMA data_version` read. SQLite data-version values are meaningful for comparisons on the same connection, not as a global revision across newly opened connections. In `fast_scoped_jobs()` and `overview()`, the new condition also uses `version_matches OR age < 30`. A matching version therefore bypasses the age limit indefinitely.

The isolated probe inserted a second job into a fixture, aged the cache by 120 seconds, and still received the original one-job result. Both freshly opened connections returned data version 1. Expired readiness and changed user decisions can also remain in cached dictionaries.

Fix: use a bounded cache lifetime plus a real ledger revision, or a correctly maintained connection for revision detection. Include profile, employer policy and matching-version changes in invalidation. Check expiry at read time. Counts and listings must use the same filtered data.

References: `modules/dashboard_api.py:71`, `:151`, `:205`, `:282`; `output/audit-2026-11-23/probe-results.json`.

**2. P0 — Stored assessments can still survive profile and policy changes.**

Missing hashes are treated as current using `stored_assessment.get('profile_hash', profile_hash)` and the equivalent content expression. Legacy assessments generally have no hashes. The probe supplied a Rust-only profile and received a stored Python match. The fallback cache key uses description content rather than all requirements and access fields, and does not include employer-policy or matcher versions.

Fix: a missing fingerprint requires recomputation. Fingerprint relevant title, company, description, location/access, source requirements, candidate profile and policy/matcher versions. Keep availability expiry separate from timeless skill matching so a cached assessment cannot claim current verification.

Reference: `modules/dashboard_api.py:151`; `output/audit-2026-11-23/probe-results.json`.

**3. P0 — Applied/hidden state is not reliably durable or consistent.**

The website saves IDs in localStorage. In snapshot mode it does not send an application update to the backend. Outside snapshot mode it ignores save errors and does not check `response.ok`. A probe returned HTTP 401 for the save; the job was still presented locally as applied without reporting the sync failure. Undo removes local IDs only. Applications are rendered mainly from local IDs and the in-memory card cache, so titles/history can be incomplete after reload or on another device.

The database sticky-status set was updated during this review and now includes `APPLIED`. That specific protection has improved. However, the captured `vacancy_contract.STOP_STATUSES` and the separate audit-script sticky set still omit `APPLIED`. The endpoint changes `status` without setting a coherent user decision/application state. An audit can reset it, and counts or automation readiness can disagree with the list filters.

Fix: define user decisions once, store them durably per user, and make apply, dismiss and undo use that model. Retain browser storage as a cache/outbox, with acknowledgement, retries and visible pending/failure state. Keep a user's report that they applied distinct from an automatically observed employer receipt. Make refresh/audit/rediscovery preserve these decisions.

References: `static/workspace.js:247`, `:371`; `modules/dashboard_api.py:517`, `:531`; `db/database.py`; `modules/vacancy_contract.py`; `scripts/refresh_verified_opportunities.py`; `frontend-probe-results.json`.

**4. P0 — Fresh discovery and cloud delivery need evidence, not a running label.**

The reviewed local ledger contains 1,759 records; its newest creation is November 22. The exported source state still describes an unfinished November 22 cycle, 101 source errors, 61 unchecked sources and an offline local heartbeat. These local files do not establish the current VM state, but they do not substantiate continuous successful cloud updates either. Republishing the files on November 23 does not make the underlying jobs newly discovered.

The worker combines discovery, deep verification, rescoring, export, notifications and deployment. Some synchronous all-ledger processing runs inside async functions. The work-window timeout does not bound every export/scoring stage, and cancelling `to_thread` work does not terminate the underlying thread. A healthy API process or heartbeat alone is insufficient proof that cycles complete.

Fix: expose machine/worker identity, heartbeat, cycle ID, current stage, stage deadlines, last completed cycle, per-source last attempt/success and last successful cloud publication. Persist leads promptly and process enrichment/verification through a resumable queue. Keep discovery responsive when one source or a deep check stalls. Observe at least two completed production cycles and a known record reaching the website.

References: `modules/scout_service.py:71`, `:134`; `modules/job_scout.py`; `modules/evidence_discovery.py`; exported `data/discovery.json`.

**5. P0 — Deployment scripts can undo the production separation.**

`config/job-mcp.service` correctly sets `DISABLE_SCHEDULER=true` and has a separate scout unit. But `scripts/deploy_to_vm.sh` generates a different API unit without this setting and does not install the separate scout unit. Running that script can put discovery back inside the API process. Nginx definitions also differ; the standalone configuration serves mutable asset names with seven-day `immutable` caching, while Firebase uses revalidation. The provided Nginx files only demonstrate HTTP service, while the website's default API URL is HTTPS.

Fix: use one production definition for API, scout, environment, paths, proxy and TLS. Use hashed assets or revalidate mutable assets consistently. Check actual HTTPS, certificates, CORS, authorized API reads/writes and publication credentials. Use consistent SQLite backups; do not overwrite a live ledger by copying only its main file in WAL mode. Keep a rollback artifact and verify loaded code/build IDs after deployment.

References: `config/job-mcp.service`, `config/job-mcp-scout.service`, `scripts/deploy_to_vm.sh`, `nginx_job_mcp.conf`, `modules/workspace_auth.py`.

**6. P1 — The cloud store is still JSON publication, with incomplete details.**

Firestore is not configured or implemented. The new hosted snapshot-first branch improves anonymous Firebase Hosting loading, but it still downloads a JSON feed and cannot write user state to a shared cloud database. Its background reconciliation replaces counts with VM counts without fetching the corresponding live jobs and keeps snapshot state, yet may label the workspace connected.

Exports truncate descriptions to 180 characters and remove most evidence. Details preferentially use the card cache, so the hosted Details dialog has neither full requirements nor the evidence needed for meaningful manual review. The export also limits excluded entries to 50, while overview counts come from the larger ledger. Pagination cannot recover records absent from the file.

Fix: implement a cloud read model with paginated job summaries, separate complete job-detail records, hiring news, walk-ins and source status. Firestore fits the existing Firebase setup. The VM should upsert source-owned fields and publish deletions/closures safely; per-user decisions must remain separate. Keep a versioned CDN snapshot as fallback. Use the same generation/count semantics across overview, listings and discovery metadata. Make actual data mode and timestamps explicit.

References: `static/workspace.js:61`, `:279`; `modules/dashboard_export.py:87`, `:96`, `:108`, `:127`; `modules/snapshot_publication.py`.

**7. P1 — Telegram coverage is partial and insufficiently diagnosed.**

Only the requested `@Jobs204` and `@ml_ds_ai_jobs` are configured. The last recorded results are respectively EMPTY and connection ERROR on November 22. The ledger has 11 October Jobs204 records. No fresh successful ml_ds_ai_jobs ingestion is demonstrated.

The active adapter reads one public `t.me/s/` page and text only. It lacks a persisted message cursor, backlog recovery, edit/deletion handling, media/PDF extraction and a connected Telegram client for groups without public history. An EMPTY result does not distinguish no posts, no relevant posts, inaccessible previews and parser failure. The code can retain a hiring announcement without an ATS link; application links are needed for separate job records, so the previous ATS-only explanation was incomplete.

Fix: store per-channel last message ID, fetch outcome, posts scanned/matched and extract failures. Use public previews for public channels and an authorized existing client session when group history requires it. A bot is not a general historical-message reader. Label unavailable access explicitly. Add catch-up and supported attachment extraction, with accurate dates and source permalinks. Feed announcement leads into the same durable enrichment queue.

References: `modules/announcement_discovery.py:32`, `:107`, `:181`; `modules/discovery_settings.py:18`, `:22`, `:74`.

**8. P1 — Current cadence cannot mean every source/role is checked continuously.**

The profile contains 28 target roles and 16 locations. With five configured boards, the generated query matrix has 2,240 combinations. Only 24 are selected per board batch, subject to a 900-second interval. Ideal uninterrupted coverage takes roughly 94 batches; failures and verification add time. Telegram's 60-second setting is only checked when the shared cycle runs, and the worker also takes breaks.

Fix: define measurable coverage targets. Prioritize the user's main roles/locations and fresh feeds, rotate the wider matrix separately, and make last-check age visible. Give Telegram/fast feeds independent due scheduling rather than tying them to an entire portal/verification batch. Connected Instagram accounts, YouTube feeds and custom news feeds are currently unconfigured; public web search is a separate, partial coverage method.

References: `modules/board_discovery.py`, `modules/discovery_settings.py`, `config/discovery_settings.json`.

**9. P1 — Manual verification and contact export still contain provenance flaws.**

The repaired `refresh_verified_opportunities.py` now performs actual checks, which is an improvement. However, it computes assessment before fetching and constructs the verification hash from the stored description rather than persisting and assessing freshly returned requirements. It also gives non-open checks an expiry equal to checked_at, causing the contract to discard their state as UNKNOWN immediately. Availability and eligibility should be separate, and closed evidence should not disappear just because a successful-open TTL elapsed.

`get_sqlite_contacts()` invents a LinkedIn source, a current observation timestamp and a generic source quote when evidence is missing, then calls the contact PUBLIC_SOURCE. The reviewed 100 email records currently have these fields populated; this finding is about the unsafe fallback behavior, not a claim that all those records are fake.

Fix: bind checks and eligibility to the actual fetched posting version. Prefer current source requirements over a text-length heuristic while preserving older versions as history. Retain explicit BLOCKED/NEEDS_LOGIN/CLOSED outcomes with separate retry scheduling. Missing contact provenance must stay missing/unverified.

References: `scripts/refresh_verified_opportunities.py`, `modules/ingest.py`, `modules/url_validator.py`, `modules/vacancy_contract.py`, `modules/dashboard_export.py:13`.

**10. P1 — Automatic refresh disrupts browsing; timeouts still have a gap.**

The one-minute refresh calls `switchView(state.view)`, which resets page, search, kind and visa filters. The isolated frontend probe confirmed a Python/internship/page-3 selection becoming blank filters and page 1. The API timeout is cleared as soon as response headers arrive, before `response.json()` completes. The probe simulated headers arriving followed by a stalled body; it remained waiting beyond the scaled deadline without loading fallback. Static snapshot fetches have no deadline either.

Fix: refresh the data without changing navigation/filter state. Bound response-body reads and snapshot requests, cancel obsolete requests and recover without repeated skeleton screens. Use the current cloud-first loading path on every supported hosting hostname, and distinguish cached snapshots from successfully synchronized data.

References: `static/workspace.js:16`, `:61`, `:133`, `:734`; `output/audit-2026-11-23/frontend-probe-results.json`.

**11. P2 — Publication state, tests and repository hygiene need consolidation.**

The worker exports runtime before Hosting publication, then records the publication result locally after deploy. That final result is not included in the deployment that just finished. There are legacy/canonical frontend copies, multiple deploy units and scripts, and no Git repository detected in the earlier check. Source/release drift was observed during review; by the final hash check the current JS and HTML release copies matched their source. This proves local consistency at that check, not live deployment consistency.

Fix: publish a generation manifest/build ID, keep cloud health independent of a full Hosting redeploy and verify the served IDs. Document canonical entrypoints and retire obsolete ones deliberately. Add targeted regression tests for the reproduced gaps; existing constant-membership tests do not prove real state survives rediscovery. Keep source-control or timestamped backups and reproducible dependency/deployment records.

## Verification performed

- All Python files in `modules/`, `db/` and `scripts/` parsed successfully.
- Existing Python suite: **152 passed**, with 219 deprecation warnings, in **67.97 seconds**. Tests use isolated ledgers and disabled scheduler/dry-run fixtures.
- Existing Node suites: **24 passed**. A test-only preload unreferenced browser polling timers so the runner could terminate. This did not change production JavaScript.
- Additional offline Python probes reproduced stale SQLite caches and reuse of an assessment without profile/content fingerprints.
- Additional fake-DOM/fake-transport probes reproduced a stalled response-body read, filter resets and an ignored HTTP 401 application-save result.
- Local read-only review query: **2.0012 seconds cold**, **0.0036 seconds warm**, 435 review results, 12 returned on the page. This is not a VM HTTP benchmark.
- Local ledger/export evidence and source/release hashes were inspected. No live deployment, Telegram fetch, employer check or cloud write was performed by this review. Previously attempted live reads were blocked by this execution environment's refused proxy; that is not evidence that the user's VM is down.

Reproductions: `output/audit-2026-11-23/audit_probes.py`, `frontend-probes.cjs`, `probe-results.json`, `frontend-probe-results.json`, `local-benchmark.json`.

## Recommended implementation order

1. Repair cache invalidation, coherent user decisions, request deadlines and refresh behavior while keeping the new cloud-first loader.
2. Consolidate production units and verify actual discovery/recheck/export/publication completion on the VM.
3. Introduce Firestore summaries/details, source health and private user state; retain the existing SQLite engine ledger and CDN fallback during migration.
4. Add Telegram access/cursors and durable enrichment work, then expand configured social/news coverage.
5. Deploy the tested build to the VM and Firebase, verify served build IDs, cloud writes and user state on a second browser, and document observed results without invented counts or latency guarantees.
