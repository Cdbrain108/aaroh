# Aaroh repair status — 30 October 2026

The implementation from the 29 October Codex chat has been resumed and tested locally. **The live Firebase site and VM have not been updated.** External publication and real Chrome testing remain blocked by this session's environment.

## What now works locally

- One shared discovery cycle owns ingestion, counts, notifications, export and runtime state. A cross-process lock prevents overlapping cycles; a restart respects the saved 15-minute break. Query rotation persists between runs.
- Vacancies require source requirements, candidate eligibility, suitable-employer evidence, current posting identity and a working application form. An Apply link, a successful page load, an employer homepage or an unsupported `OPEN` flag cannot establish readiness.
- The synthetic generators and legacy heuristic recruiter writer are retired. Source-backed contact evidence is persisted separately from mailbox delivery. There is no generated roster of target employers.
- The dashboard defaults to verified vacancies, uses compact rows and evidence details, groups employer leads separately, supports employer-diverse sorting, and drops expired snapshot verification from both rows and counts.
- Canonical LinkedIn slug/numeric URLs share identity. Duplicate source rows are grouped while their stored records and application history remain intact. Existing submission/rejection decisions take precedence over rediscovery.
- A durable Telegram outbox attempts at most three new verified vacancy alerts per cycle. Confirmed deliveries are deduplicated across restarts. An interrupted/ambiguous send is retained as `UNCERTAIN` instead of blindly retried. Commands are restricted to the configured chat and use a durable update cursor.
- Approval binds the posting URL, description, candidate profile and selected resume checksum. The cloud can use a recorded resume fingerprint; the PC must possess and validate the actual PDF. A changed approval pauses staging.
- Authenticated worker routes enforce lease ownership. A lost server connection cancels local automation. One PC browser task owns the local staging lock. Pause, resume and cancellation are available from Applications.
- Chrome staging requires the existing configured visible session. It preserves candidate edits, verifies entered values and file identity, keeps frame identity, and pauses for unknown required answers. It does not click submit-type controls. Receipt detection requires new employer confirmation text after the application form is gone.
- The hosted frontend supports an authenticated HTTPS backend connection. API responses are private/no-store; CORS permits the configured Hosting origins. Profile edits merge instead of erasing the rest of the profile. Resume uploads validate the PDF before replacing the selected document.
- A dedicated `firebase_deploy/release/` build contains only the current UI and sanitized snapshots. Candidate profiles, application events, generated pitches and unused legacy assets are excluded from this public release.

## Validation evidence

| Check | Result |
|---|---|
| Python regression suite | **126 passed**; warnings are predominantly existing datetime/framework deprecations |
| JavaScript regression suite | **24 passed** using Node's in-process test mode |
| JavaScript syntax | Passed |
| Current local HTTP service | Dashboard, assets, overview, jobs, review, organizations and sessions returned 200 |
| Source/build parity | Current workspace JS/CSS/icons match the release bundle |
| Discovery attempt | Six board query batches attempted; all six reported errors/unconfirmed responses through the unavailable proxy; zero new records |
| Notification delivery in validation | Disabled; no Telegram/recruiter messages sent |
| Visual desktop/mobile and live ATS form test | **Unverified**: Computer Use reports no connected apps/browsers and an unavailable native pipe |
| VM update | **Blocked**: SSH execution is explicitly disabled by the managed environment, although the port is reachable |
| Firebase update | **Blocked**: deployment reports invalid/expired CLI credentials and requests `firebase login --reauth`; direct HTTPS access also fails through the configured proxy |

Logs: `scratch/resumed-tests-release.log`, `scratch/resumed-ui-tests-release.log`, `scratch/resumed-http-checks.json`, `scratch/resumed-live-cycle.log`, and `scratch/resumed-firebase-deploy.log`.

At the final local check, **564 ledger rows were preserved**, representing **557 distinct listings**: **0 verified, 111 needing review, 446 excluded**. Raw-ledger classification has 453 excluded rows before duplicate grouping. These are existing records, not newly discovered vacancies. No integration-test fixtures were found in the production ledger.

Consistent SQLite backups were created before reassessment, most recently `artifacts/ledger_before_reassessment_20261030T004744Z.sqlite`. The release checksum manifest is `artifacts/aaroh-release-manifest-20261030.json`.

## Continue deployment from an environment with access

1. Deploy the reviewed Python source and requirements to the existing VM, retaining its authoritative ledger and secrets. Stop its old independently scheduled bridge before enabling the replacement server. Back up the VM database before its additive migrations. Do not replace it with the PC ledger.
2. Install `requirements.txt` in the VM virtual environment. Run a single `main:app` process under the VM's service manager, behind the existing HTTPS reverse proxy. `run_on_vm.sh` installs the requirements and runs this process on loopback port 8080. There is no automatic package-install or service-change claim in this report.
3. Supply `AUTOAPPLY_ACCESS_TOKEN` securely on the server and PC. Configure `AUTOAPPLY_ALLOWED_ORIGINS` for the actual Hosting origins. Keep `TG_CHAT_ID` explicit; credentials never select an arbitrary chat from updates.
4. Run `python scripts/prepare_worker_profile.py` on the PC when selecting a resume. Keep the candidate profile and its recorded resume SHA-256 synchronized with the server. Resume paths can differ across machines; content and application answers must match.
5. On the PC, configure `AUTOAPPLY_SERVER_URL` to the HTTPS backend and `AUTOAPPLY_ACCESS_TOKEN`; open the existing logged-in Chrome debug session, then run `python scripts/remote_worker.py`. The VM never drives the user's browser.
6. Build and publish Hosting from the project directory:

   ```powershell
   python scripts/build_workspace.py
   Set-Location firebase_deploy
   firebase login --reauth
   firebase deploy --only hosting --project samvaad-ai-db3a1 --non-interactive
   ```

7. Open the hosted dashboard and use **Connect workspace** with the HTTPS backend and token. The token is retained only in that tab's session storage. A failed authenticated request does not silently fall back to public data.
8. Verify two live discovery cycles plus a service restart; confirm real source responses, deduplicated alerts, current dashboard data, and saved cadence. Then use a controlled ATS form to check field values, file identity, unknown answers, pause/resume, disconnects and manual submission receipts. Inspect desktop and mobile layouts before calling the release fully verified.

The current local preview is `http://127.0.0.1:8088`, launched with scheduling and notifications disabled for verification. Its saved next-run timestamp describes when another discovery cycle is eligible; it does not mean a background cycle is running in this preview.

## Remaining limitations

Live vacancy quality, source coverage, cloud delivery, and the complete Chrome interaction remain unproven until the above live checks run. Client-rendered application forms or blocked/login-only sources remain review leads when an HTTP check cannot establish their form. Some official PDF/email-only calls also need a source-specific verification adapter. Employer aliases and company-size evidence need ongoing source maintenance. Cross-board copies without a common requisition identity are not merged solely because their titles match.

This report supersedes earlier claims that hundreds of stored rows were all verified jobs or that a rebuilt local JSON file updated Firebase Hosting.
