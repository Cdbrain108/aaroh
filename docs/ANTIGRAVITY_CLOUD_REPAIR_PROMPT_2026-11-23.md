# Prompt to send to Antigravity

Please repair Job_MCP end to end and update the existing cloud deployment. Read `docs/ANTIGRAVITY_REPAIR_AUDIT_2026-11-23.md` first. It includes an architecture map, confirmed defects and offline reproductions in `output/audit-2026-11-23/`. Check the captured file versions against the current files because changes were arriving during the audit.

My required experience is simple: jobs and review leads load quickly, fresh opportunities keep arriving from supported sources, full details are readable, and “Yes, I applied” or “Not interested” hides the job reliably. My decisions must survive reloads, rediscovery and switching devices. Preserve my saved roles, experience, batch, locations and employer exclusions. Do not manufacture verification or walk-in details to increase counts.

Complete the following in order. Keep the useful Python 3.10, SQLite WAL, real verification and local Chrome approval/staging protections. The new cloud-first loader and restored Details/Applied buttons should be completed, not replaced with another VM-first flow.

1. FIX THE EXISTING DATA AND UI CONTRACT

Correct `DashboardStore` cache invalidation. `PRAGMA data_version` on a newly opened connection is not a reliable global revision, and `version_matches OR cache_age < 30` can retain stale results forever. Use a real revision and a bounded TTL. Include profile, policy, matcher and relevant posting changes. Missing assessment fingerprints must trigger recomputation. The audit fixture added a second job and still received one after 120 seconds; another fixture returned Python matches for a Rust-only profile. Add regression tests that cover those actual behaviors, plus expiry and changed employer policy.

Keep loading cloud/CDN data first. Bound complete response-body reads and static fetches, not only time until headers. Keep listing data and counters from the same generation. A VM overview response alone must not make a static job list look live. Background refresh must preserve search, filters, selected tab, page and open details, and it must cancel obsolete requests.

Publish complete job-detail records separately from small list summaries. The current 180-character description and stripped evidence are insufficient for manual review. Make Details load the complete source-backed requirements and current check result without depending on the VM. Keep accurate posted, discovered, checked and published timestamps distinct.

2. MAKE USER TRACKING DURABLE

Define one consistent model for applied, hidden, dismissed and undo decisions. The database sticky set now includes APPLIED, but other contracts and the audit script still use different sets. Make all rediscovery, rechecks, manual audits, counts and staging eligibility respect the same definitions. Preserve a user's self-reported application separately from a confirmed employer receipt.

Store decisions per user in the cloud. Browser storage can cache them and queue offline actions, but it must not be the sole record. Check acknowledgement/HTTP status, retry queued changes and show pending or failed synchronization honestly. Undo must update the durable record. Applications must load complete history on a new browser, not only local IDs and the card cache. A failed save must not be described as successfully synchronized.

3. VERIFY AND REPAIR THE PRODUCTION WORKER

Use one canonical API unit and one canonical scout unit. The API must have DISABLE_SCHEDULER=true when the separate scout owns discovery. Repair the deploy script so it installs those same units instead of generating a conflicting API unit. Keep heavy search/scoring work out of API request handling and avoid blocking the async worker heartbeat.

Track worker/machine identity, heartbeat, cycle ID, current stage, deadline, last completed cycle, per-source attempts/successes, next due time and last acknowledged publication. Persist new leads promptly. Separate bounded discovery from resumable enrichment/verification so slow checks cannot prevent later source results from being saved. Recover after exceptions, worker restarts and interrupted publication.

The saved local state still contains a November 22 unfinished cycle, an offline heartbeat and 101 source errors. Do not infer the VM's current state from that file alone: inspect the actual deployed unit, loaded code, logs and recent completed cycles. Show evidence of at least two completed production cycles and a genuine record update reaching the website.

4. IMPLEMENT THE SHARED CLOUD STORE

Use Firebase Firestore, which fits the existing Firebase Hosting project, unless an existing provisioned store is demonstrably more suitable. Implement the integration rather than listing it as future work. Keep SQLite as the engine ledger during migration and Firestore as the published read model and durable user-state store; document field ownership so VM updates cannot overwrite user decisions.

Provide paginated job summaries, complete job details, walk-ins, hiring announcements, source/cycle health and private user profile/application records. Use stable requisition/event IDs and idempotent upserts. Propagate confirmed closures/deletions safely without deleting application history or treating a temporary fetch failure as a closed job. Maintain consistent aggregates/generation metadata. Keep a versioned CDN snapshot as fallback.

Use Firebase authentication/access rules appropriate to this personal workspace. Keep candidate answers, contact details, resumes and user decisions private. VM/admin credentials must stay server-side. Deploy required rules and query indexes. Verify that the VM can add/update a fixture, the website sees it, and a user's applied status survives a second authenticated browser. If a required cloud credential or provisioning action is genuinely unavailable, finish the reviewable code/rules/tests and state the exact remaining dependency; do not claim Firestore is implemented or deployed.

5. COMPLETE TELEGRAM AND SOURCE COVERAGE

Monitor only the two Telegram sources I supplied: @Jobs204 and @ml_ds_ai_jobs. For each, expose posts scanned/matched, last message ID, last attempt/success, extraction errors and source permalinks. Distinguish no relevant posts from missing public preview, authentication requirements and parser failure.

Use public previews where available. If ml_ds_ai_jobs needs group access, use an authorized existing Telegram client session and record unavailable access explicitly until it is connected. A bot is not a general reader of historical group messages. Add cursor-based catch-up, edit/deletion handling and supported image/PDF extraction. Preserve actual publication times. Hiring announcements without ATS links should remain visible leads; exact application links are necessary for separate job records, not for retaining the announcement.

The profile generates 2,240 board role/location/portal combinations, with 24 per batch. Define measurable freshness/coverage targets, prioritize the main preferences, and rotate wider coverage separately. Schedule Telegram/fast feeds independently of a whole portal batch. Show configured versus accessible sources accurately. Connected Instagram accounts, YouTube channel feeds and custom news feeds are currently empty; configure supported sources where available and describe public indexed search as partial coverage.

6. FINISH VERIFICATION AND PROVENANCE

Make the manual audit script persist and assess the actual freshly fetched requirements before binding verification to their hash. Avoid retaining outdated requirements merely because their text is longer. Preserve explicit CLOSED, BLOCKED and NEEDS_LOGIN outcomes separately from retry scheduling and open-check expiry. Do not turn inaccessible sources into verified vacancies.

Remove contact-export fallbacks that invent source URLs, current observation timestamps or generic evidence and then label records PUBLIC_SOURCE. Missing provenance must remain unverified. Keep synthetic walk-ins retired; use evidence-based retirement rather than broad ID prefixes that could retire a real sourced event. Restore a drive only with a current specific announcement, dates, venue and eligibility evidence.

7. TEST, DEPLOY AND PROVE THE RESULT

Retain existing meaningful tests. The audit ran 152 Python tests and 24 Node tests successfully, but additional probes exposed gaps. Add meaningful tests for database writes after caching, absent fingerprints, policy changes, expiry, response-body timeout, preserved filters, failed/retried cloud saves, undo, user decisions surviving rechecks, cloud pagination/details, Telegram access/cursors and interrupted publication. Use isolated databases and a Firestore emulator where appropriate. Do not weaken tests to match broken behavior.

Create a consistent database backup and rollback artifact before migrations. Consolidate production paths, dependencies, API/scout units, Nginx/TLS and CORS. Use hashed assets or revalidate mutable assets consistently. Build one canonical bundle and record its build ID. Deploy the tested engine to the VM, cloud rules/indexes/integration, and the same frontend to Firebase Hosting. Verify actual served build IDs and HTTPS from the browser, rather than only local file hashes or systemctl active.

Measure user-visible listing load under an unavailable VM and an available VM, full detail loading, applied/undo on two browsers, collector completion and cloud publication. Record actual timings and results. No fixed sub-150ms or complete-source-coverage claims without measurements.

Finish with the implemented changes, test results, actual deployed build IDs, observed source health and cycle/publication times, honest verified/review/walk-in counts, and exact remaining blockers. Distinguish a tested local change from a deployed and observed result. Work through these authorized repairs and deployment checks without stopping at another investigation log.
