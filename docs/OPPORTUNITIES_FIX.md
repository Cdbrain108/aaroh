# Opportunities rendering repair — 29 October 2026

The hosted export left `matched_skills` as SQLite text (180 string values in the
previous snapshot). The cards called `.slice().map()` on that text. Strings have
`slice`, but no `map`, so rendering stopped before updating the count or grid.

The API, database serializer and export now normalize list fields. Both browser
bundles also accept legacy JSON strings, comma-separated skills and missing or
malformed values. The detail drawer and overview now work from the hosted
snapshot when no API is available. The FDE API filter now matches job titles
because the stored track describes geography, not the FDE role family.

The snapshot follows the API's closed-job and verified-shortlist decisions.
High match scores do not make unverified jobs verified. The interface also
prevents stale requests from replacing newer results and offers a retry after a
load failure. The hosted connection label identifies snapshot mode.

Validation: 56 Python tests and 11 frontend regression checks passed. Every one
of the 332 stored jobs serialized successfully; all 259 visible exported jobs
rendered through both bundles. Browser UI verification was unavailable because
the computer-use connection was unavailable.

Backups are in `artifacts/opportunity_fix_backup_20261029/`.

## Publish the repaired hosting bundle

The attempted deployment did not publish: Firebase reported expired credentials.
Run these commands from PowerShell and complete the browser login yourself:

```powershell
Set-Location 'D:\DATA_SCIENCE2.0\Projects\Job_MCP\firebase_deploy'
firebase login --reauth
firebase deploy --only hosting --project samvaad-ai-db3a1
```

Then refresh the hosted site. The HTML requests the new version of `app.js`.
Python changes require restarting the backend wherever it is running; Firebase
Hosting deploys the static dashboard only.

## Refresh future job snapshots

From the project root, refresh only job data and overview without changing HR data:

```powershell
python -c "from scratch.sync_firebase_data import sync_jobs; sync_jobs()"
```

Frontend regression checks run with `node tests/opportunities.test.cjs`.
Python tests are under `tests/test_opportunity_data.py` and the existing suite.
