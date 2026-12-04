# Continuous jobs, walk-ins and hiring news

## November 27 deployment

The production scout runs on the GCP VM and publishes the VM ledger to Firestore and Firebase Hosting. The dashboard can render the initial shortlist or first review page directly from the published overview. Search and later pages load the full feed on demand. The source page reports the observation time for each source.

The scout rotates portal searches across saved roles, locations and boards. It also polls the public Gushwork, Drivetrain, Level AI and Smallest AI boards directly. New source results reach SQLite before slower posting checks. The scheduled collector exits before export to release its scraper process and HTTP threads. A dated posting, a newly discovered ledger record and a successful availability check are separate events.

To run a focused local refresh without publishing or sending alerts:

```powershell
python scripts/continuous_scout.py --once --source lever-drivetrain --source google-news-search --no-alerts --no-publish
```

## Automatic applications from this PC

On Windows, each scheduled collection also checks up to three early-career technical leads on employer career pages or their hiring platforms. Aaroh reads the public posting in a separate Chromium session and uses the configured model API to select passages about the employer, responsibilities and requirements. The job detail view keeps the full captured description, source link and retrieval date. Set `AAROH_EMPLOYER_DOM=0` to turn off these reads. The Organizations directory lists companies with an AI opening that explicitly accepts an internship, fresh graduates or a minimum of up to one year of experience.

Use `.\Run_Automatic_Applications.ps1 -Apply -ShowDashboard` to open the private dashboard on this PC at `http://127.0.0.1:8086/` when the application worker connects.

In **Jobs**, **Verified forms** lists current employer application forms. **Ready to apply** counts openings that also meet every saved preference. Select **Autofill in Chrome** on a role to fill its form with your saved details and résumé. **Check & autofill** on a review card first refreshes the employer check. The button reports which fields need your attention. You review the form and click the employer’s Submit button yourself.

Open **Organizations** and select a job title to see the employer’s description, source link and available company facts. **Ready to apply** counts roles that pass every saved targeting check. A role with a confirmed application form can still be in review if its employer’s size or type is unknown. The job details show the outstanding reason.

Run `.\Run_Automatic_Applications.ps1` in PowerShell to preview the queue. For automatic applications, open your regular Chrome window, visit `chrome://inspect/#remote-debugging`, and enable **Allow remote debugging for this browser instance** (Chrome 144 or later). Run `.\Run_Automatic_Applications.ps1 -Apply` and choose **Allow** in Chrome's connection prompt. The worker keeps the approved connection open and uses new tabs in that browser. Add `-ShowDashboard` to open Aaroh there when it connects. Keep Chrome and the worker running. Ctrl+C in the terminal stops the worker and the local scout it started.

For continuous local discovery alongside the production scout, run `python scripts/continuous_scout.py --no-alerts --no-publish` in a separate terminal. The application worker uses the local ledger and the PDF selected in `config/candidate_profile.json`. The VM owns the production feed. The local automatic worker records its sessions and receipts in the local Applications view.

Preview eligible standard Lever forms from the project directory:

```powershell
$env:DRY_RUN = 'true'
python local_worker.py --auto-apply --once
```

To run the personal Chrome application worker by itself for the lifetime of a PowerShell terminal:

```powershell
$env:DRY_RUN = 'false'
python local_worker.py --auto-apply --interval 60
```

Add `--once` for one eligible vacancy or `--job-id JOB_ID` to select a specific vacancy. Ctrl+C stops the worker. The existing staging worker and dashboard approval button still use candidate-clicked Submit.

Automatic selection requires current employer evidence, a match to the saved roles and locations, and a verified Lever application URL for the same requisition. The worker validates the selected résumé, saved fields and the final form before clicking. It leaves sign-in, CAPTCHA and uncertain questions in the visible tab. Save exact, truthful answers under `application_answers` in the local profile, keyed by the employer's question label. Re-run with the specific job ID to resume a paused automatic form before a submission attempt. If an attempt has already started, check the employer receipt. The worker records an uncertain outcome and prevents automatic replay.

The shared worker now collects supported sources using your saved roles and locations, ingests source evidence, rechecks existing vacancies, exports the dashboard, and attempts Firebase publication after each completed cycle. It does not stage or submit applications. The launchers below disable Telegram messages.

## Start on Windows

From a normal network-enabled terminal in this project, run:

```powershell
python scripts/continuous_scout.py --no-alerts --publish
```

Or double-click `RUN_CONTINUOUS_SCOUT.bat`. For a hidden background process:

```powershell
./scripts/start_continuous_scout.ps1
```

For automatic start at Windows sign-in, run `./scripts/install_scout_autostart.ps1` from your normal terminal. This registers the `Aaroh Continuous Scout` scheduled task. It has been prepared, but **was not installed during this session**. Your PC must be on and connected. For continuous operation while the PC is off, install the prepared `deploy/job-scout.service` on a network-enabled Linux host and adjust `/opt/job-mcp` to the actual project directory.

`--publish` controls dashboard publication independently of application `DRY_RUN`; it does not enable application submission. Firebase CLI must already be signed in to project `samvaad-ai-db3a1`.

## Sources and configuration

Open Sources → Edit polling settings, or edit `config/discovery_settings.json`.

- LinkedIn, Indeed, Naukri, Glassdoor and Google job searches are enabled. Queries rotate through your configured roles, locations and portals.
- Existing official employer, research and government sources remain configured. Greenhouse, Lever and Ashby endpoints are discovered from employer pages; configured Workday boards support pagination. Remotive and RemoteOK feeds are enabled.
- Public Telegram channels `Jobs204` and `ml_ds_ai_jobs` are connected to the shared pipeline.
- Recurring public web searches cover hiring, walk-ins, job news, indexed Instagram posts and YouTube announcements. Google News RSS hiring searches run alongside these searches.
- Add RSS/Atom URLs in `news_feeds`, YouTube channel IDs in `youtube_channels`, and public post/page URLs in `announcement_urls` to prioritize particular sources.
- Connected Instagram professional accounts can use numeric IDs in `instagram_accounts` with `INSTAGRAM_ACCESS_TOKEN` in the server's `.env`. The token is never exported. Inaccessible public captions show an error; private posts and image-only captions are not claimed as covered.

Default cycles allow up to 15 minutes of work followed by a five-minute break. Source intervals determine when a source is due, with retry backoff after failures; they are not guarantees of a fetch at that exact second. The page checks for updated data every minute while open.

## What verification means

Hiring posts and search snippets retain their original links and timestamps. They are leads until employer requirements and an active application route are observed. Missing publication dates stay unknown. Distinct requisitions with the same employer/title/city remain separate.

All 17 synthetic walk-in records have been retired without deleting them. New walk-in records preserve source evidence, exact dates where stated, venue, reporting time, and eligibility. Social announcements are marked Needs review. Only current employer event evidence with valid dates, a venue, and matching eligibility can be marked confirmed. Events expire and cancellations are hidden. Changed dates update the same event record.

Completed source checks are saved immediately. Discovered requirements are ingested before bounded verification batches, so interrupted cycles retain progress. Existing-job rechecks preserve applied and other user decision statuses. Changes, closures and news trigger publication even when there are no new job IDs.

## November 22 health and session validation (historical)

- `config/scout_health.json`: worker heartbeat. The API reports online only while the heartbeat is recent.
- `config/scout_runtime.json`: actual cycle outcome, source errors, query coverage, rechecks, next run and publication result.
- `output/continuous-scout*.log`: worker logs.
- `output/continuous-scout-publication.log`: private Firebase CLI output.

The full regression suite passed **145 tests**. A subsequent focused run passed **26 tests**, including the bounded ingestion changes. Four JavaScript readiness/expiry checks and module syntax checks also passed. The local walk-in API returned HTTP 200 and zero synthetic records.

The worker was started and its heartbeat verified. Its 58 attempted source checks reported network failures because this execution environment routes outbound requests through a refused proxy. That worker was stopped, and the saved runtime accurately reports the block. **Live source recovery, hosted publication and a remote 24/7 deployment were not completed.** Run the launcher in your normal environment to activate them; no proxy or security restrictions were bypassed here.

Browser layout verification was blocked: Playwright could not create its Windows subprocess pipe, and the browser/computer-use tool could not initialize its kernel assets. The browser-check script is available at `scratch/continuity_browser_check.py` for execution in a normal environment against a local server on port 8086.

The current local preview is served by `scripts.workspace_server` at `http://127.0.0.1:8086`, with its scheduler disabled for verification. The standalone worker is the intended discovery owner.
