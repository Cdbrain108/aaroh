# Discovery continuity review — 22 November 2026

The current code does **not** yet provide dependable, continuous coverage of all relevant jobs, walk-ins, news, and social announcements. It has real discovery and verification components, but the walk-in section and several coverage claims do not match the implementation.

## Evidence from this review

- The local ledger contains 1,624 jobs. Only one has an unexpired verification timestamp at the audit time; that timestamp alone does not establish eligibility or readiness. There are 1,182 rows with a publication date.
- The saved source state contains 133 sources: 128 last reported ERROR, one WORKS, and four EMPTY. Many errors were gzip/brotli decoding failures. These are historical results, not a new successful survey of those sources.
- The saved scout runtime reports a TypeError, zero new records, and zero verified-ready records. Its last completion was 22 November at 05:34 UTC, with a next-run time of 05:49 UTC that had already passed when reviewed. This does not establish that the remote VM service is currently running.
- All 17 walk-ins come from hardcoded `SEED_WALKIN_DRIVES`. The refresh function only reseeds that list. It does not retrieve or verify current announcements, exact event dates, venues, registration status, or deadlines. Nevertheless, all 17 records are labelled VERIFIED_ACTIVE and the UI calls them confirmed.
- The saved hosted bundle has eight hardcoded news items; the source state contains one actually fetched update. Before this repair, the exporter replaced fetched updates with its example list.
- The active default job-board settings enable LinkedIn and Indeed. Naukri, Glassdoor, and Google are supported configuration choices, rather than sources all enabled by default.
- Telegram channel settings and a legacy Telegram collector exist, but the shared recurring scout does not call that collector. There is no implemented Instagram or YouTube announcement collector. Their names in seed records do not provide integration.
- Board searches use six role/location queries per batch across a fixed location list. They do not currently use the passed preferred-location selection. Coverage of 28 configured roles takes multiple cycles.
- Firebase Hosting serves saved JSON. The continuous worker must run separately. Automatic publication is gated on new record IDs, so changes to existing jobs, closures, news, or runtime alone do not trigger publication. Final runtime export also happens after the deployment step.

## Repairs completed locally

1. Preserve the numeric source counter after job verification. Previously the counter was replaced by the validated-job list, causing the next board search to fail when adding one.
2. Remove wire encoding and length headers when reconstructing a response from already decoded bytes. Previously HTTPX attempted to decompress gzip/brotli content a second time.
3. Preserve fetched news in the exporter instead of replacing it with hardcoded announcements.

No production publication or discovery service restart was performed. Existing walk-in seed records and previously published JSON have not been corrected by these code changes.

## Validation

- Full baseline suite before repairs: **116 passed, 10 failed**. Failures involve experience expectations, dashboard projections, application identity/queue behavior, authentication/CORS, and export compatibility. Some may reflect fixture or saved-profile assumptions; they require investigation before attributing all of them to production behavior.
- Focused suite after repairs: **11 passed**, including compressed JSON and HTML responses, persistence with numeric source counts, source failure/cache behavior, and preservation of fetched news.
- A read-only live source attempt could not connect from this environment (`ConnectError`). Recovery of public sources has therefore not been verified here.
- The full suite was not rerun after the focused fixes; its unrelated baseline failures remain unresolved.

Logs and inventory:

- `scratch/continuity-audit-tests.log`
- `scratch/continuity-audit-targeted-final.log`
- `scratch/continuity-audit-inventory.json`
- `scratch/continuity-audit-live-source-probes.json`

## Work needed to meet the intended behavior

1. Replace walk-in seeds with source-backed event ingestion. Retain the announcement URL, employer, role, exact local date/time and timezone, venue, batch eligibility, evidence quote, verification time, and expiry. Unconfirmed events must not be presented as confirmed travel destinations.
2. Connect configurable public Telegram feeds and legitimate Instagram/YouTube announcement access to the shared ingestion path. Social posts should lead to employer verification and retain their original evidence; unavailable accounts must have a visible source status.
3. Verify the always-on worker, restart recovery, heartbeat, error reporting, and actual source connectivity on its operating host.
4. Recheck existing vacancies on a bounded rotation, expire old checks, and publish changed records and news even when no new job IDs were added.
5. Make role/location coverage observable, honor configured preferences, and investigate the ten baseline test failures.

The practical target is measurable coverage of supported sources, with honest freshness and source failures. Complete coverage of every portal or private social account cannot be guaranteed.
