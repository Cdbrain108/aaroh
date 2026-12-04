# AutoApply-MCP Production Runbook

**Product Mission:**
Autonomous, truthful job discovery for **Anuj Kesharwani** (B.Tech AI 2024, targeting Generative AI / Agentic AI / LLM Engineer roles).
Safe handoff loop: **"Cloud VM finds → I command (/approve) → durable SQLite queue → local PC worker stages in visible Chrome → candidate clicks Submit → verified employer receipt marks applied"**.

---

## 1. System Architecture

```
+-------------------------------------------------------------------------+
| Oracle Cloud VM (80.225.230.194)                                        |
| - job-scout.service running 24/7                                        |
| - Polling ATS Boards (Greenhouse, Lever, Ashby) + JobSpy + Telegram     |
| - Truthful Ingestion Gate (min 200-char JD, canonical req IDs)         |
| - Selection Scorer (0.0 for unrelated roles; no unearned baseline)       |
| - Visa & Remote Detector (worldwide remote vs US-only locked)           |
| - Telegram Bot: alerts candidate; /approve enqueues session             |
+------------------------------------+------------------------------------+
                                     |
                                     | Enqueues session into
                                     v
+-------------------------------------------------------------------------+
| SQLite Ledger (db/jobs_ledger.sqlite)                                    |
| - jobs_ledger: Sticky statuses (APPROVED, QUEUED, STAGED, APPLIED)       |
| - application_sessions: QUEUED -> CLAIMED -> STAGED -> CONFIRMED        |
| - availability_status: OPEN | CLOSED | BLOCKED | UNKNOWN | NEEDS_LOGIN   |
+------------------------------------+------------------------------------+
                                     |
                                     | Polled by
                                     v
+-------------------------------------------------------------------------+
| Local PC Worker (local_worker.py on Windows 11)                         |
| - Connects via Chrome DevTools Protocol (CDP port 9222)                  |
| - Stages form & uploads Resume@Sept.pdf in visible Chrome                |
| - Pauses before final Submit button (ALLOW_AUTO_SUBMIT=false)            |
| - Candidate reviews prefilled fields and clicks "Submit" with mouse      |
| - Worker detects confirmation & marks CONFIRMED_SUBMITTED                |
+-------------------------------------------------------------------------+
```

---

## 2. Daily Operations & 1-Click Batch Files

### Step 1: One-Time Login (First Time or Cookie Expiry)
Double-click `Login_Once_In_My_Chrome.bat`.
This opens LinkedIn, Naukri, and Indeed inside `./chrome_profile`.
Log in once. All session cookies and authentication tokens persist locally on disk in `./chrome_profile`.

### Step 2: Launch Chrome in Debug Mode
Double-click `Launch_Chrome_Debug.bat`.
This starts Google Chrome with `--remote-debugging-port=9222` using your AutoApply profile.
Leave this Chrome window open while you work.

### Step 3: Run the Local Staging Worker
Double-click `Run_Local_Worker.bat` (or run `python local_worker.py --poll`).
The worker attaches to your running Chrome over CDP. It prints:
```
======================================================================
🤖 AutoApply-MCP Local PC Worker
   Candidate: Anuj Kesharwani (B.Tech AI 2024)
   Worker ID: worker_pc_ANUJ_DESKTOP_1234
   CDP URL:   http://127.0.0.1:9222
   Mode:      Continuous Polling
======================================================================
✅ Chrome CDP detected on http://127.0.0.1:9222. Ready to attach.
[12:00:00] 💤 Queue empty. Waiting for /approve commands...
```

### Step 4: Approve from Telegram
When the VM discovers a high-fit job matching your skills, you receive an alert on Telegram with fit score, lagging skills, and `/approve <job_id>`.
Reply with:
```
/approve nk-123456
```
The bot responds:
```
✅ Application Approved & Queued for Local Chrome!
Job: Generative AI Engineer @ Sarvam AI
Session: sess_17929845_abc123
Status: QUEUED
🔒 Safe Handoff: Role queued. Your local worker will stage the form in visible Chrome.
```

### Step 5: Candidate Reviews and Clicks Submit
Your local worker instantly claims the session, navigates to the application URL in your open Chrome, fills your details, attaches `Resume@Sept.pdf`, and highlights the submit button with a gold glow.
The worker prints:
```
======================================================================
🛡️ APPLICATION STAGED IN VISIBLE CHROME FOR HUMAN EYE-CHECK
Candidate: Anuj Kesharwani (Generative AI / LLM Engineer)
Company:   Sarvam AI
Role:      Generative AI Engineer
Job ID:    nk-123456
----------------------------------------------------------------------
👉 1. Switch to your Chrome window to review prefilled answers.
👉 2. Verify your attached resume (Resume@Sept.pdf).
👉 3. Click the employer's "Submit Application" button with your mouse.
----------------------------------------------------------------------
[ENTER] Confirm submitted  |  [C] Cancel
======================================================================
```
Click "Submit" in Chrome, then press ENTER in the worker console (or let the worker auto-detect the employer receipt).
The job is marked `APPLIED_SUCCESSFULLY` and locked against re-application!

---

## 3. Cloud VM Scout Service Management

The discovery service runs on Oracle Cloud Ubuntu at `80.225.230.194` under systemd service `job-scout.service`.

### Check VM Service Status
```powershell
ssh -i "$HOME/.ssh/oracle_key.key" ubuntu@80.225.230.194 "systemctl status job-scout.service --no-pager"
```

### View Live VM Logs
```powershell
ssh -i "$HOME/.ssh/oracle_key.key" ubuntu@80.225.230.194 "journalctl -u job-scout.service -n 50 -f"
```

### Restart VM Service
```powershell
ssh -i "$HOME/.ssh/oracle_key.key" ubuntu@80.225.230.194 "sudo systemctl restart job-scout.service"
```

---

## 4. Hard Safety Rules & Policy Constraints

1. **`ALLOW_AUTO_SUBMIT = false` strictly enforced.**
   - The agent never programmatically clicks the final submit button on employer ATS or job boards.
   - The user's physical click in their visible Chrome browser is the sole submit mechanism.
2. **Zero Fake Data / Zero Score Inflation:**
   - Descriptions <200 chars are assigned `status="NEEDS_DETAILS"` and `lead_only=True` (never marked `READY_TO_APPLY`).
   - Unrelated roles (e.g. clerk, non-AI) score `0.0` points (no unearned baseline points).
   - Unknown dates receive `0.0` freshness points.
3. **Sticky Status Protection:**
   - Once a job reaches `APPROVED_BY_USER`, `QUEUED`, `STAGED`, or `APPLIED_SUCCESSFULLY`, re-scouting never rolls its status backwards.
4. **Non-Destructive Ledger Integrity:**
   - Job rows are NEVER deleted from `jobs_ledger.sqlite`.
   - Closed or expired vacancies update `availability_status="CLOSED"` and (if not approved/applied) become `ARCHIVED_CLOSED`.
5. **DOM Security Hardening:**
   - The security vulnerability `window.__antigravityApprove` has been removed from browser DOM injection.

---

## 5. Offline Test Suite

Run all offline unit and integration tests (using SQLite fixtures and mocked HTTP transports):
```powershell
cd 'D:\DATA_SCIENCE2.0\Projects\Job_MCP'
python -m pytest -q
```
Current test suite status: **40 passed in 3.30s**.

---

## 6. Secret Rotation

- **SSH Keys:** Private key is stored at `C:\Users\Anuj Kesharwani\.ssh\oracle_key.key` (chmod 600 equivalent).
- **Telegram Tokens:** Managed strictly via local `.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID=7148265485`).
- Never commit `.env` or SSH keys to git or logs.
