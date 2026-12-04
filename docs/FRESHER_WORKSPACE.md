# Aaroh: fresher discovery and workspace rebuild

## What changed

- A single policy checks the full description, structured experience, the saved
  0.5 years of experience, actual profile skills, degree, graduation batch,
  enrollment requirements, location access and explicit sponsorship wording.
- Missing experience goes to review. Required experience above one year is
  excluded even if the title says junior or AI engineer. A one-year minimum
  goes to review when the profile records only half a year.
- The policy recognizes written numbers, months, decimal years and Unicode
  ranges. Preferred qualifications remain distinct from mandatory ones.
- Ingestion preserves experience and provenance on rediscovery. Unknown dates
  no longer become “Recently” or earn a recency bonus.
- Curated example-job generators were removed from the international/FDE scouts.
  Legacy curated records remain auditable and require an official re-fetch.
- Recruiter resolution no longer invents email addresses or treats a DNS record
  as mailbox verification. Contacts come from public career/team/contact pages
  and include their source. A past posting does not prove someone was hired.
- The dashboard defaults to profile matches, with separate review and exclusion
  views. Its light theme, optional dark theme, responsive navigation, cards,
  evidence drawer, profile editor, source table, contacts and notices replace the
  previous interface. Fit is shown as matching skills, not selection odds.

## Run the workspace

From the project root:

```powershell
python -m uvicorn scripts.workspace_server:app --host 127.0.0.1 --port 8086
```

Open <http://127.0.0.1:8086>. This server runs discovery without Telegram or email
dispatch. It checks due sources every minute, using the configured per-source
cadence. Set `DISABLE_SCHEDULER=true` for a preview without background discovery.

The original `main.py` also uses the new source/scoring pipeline. Its existing
messaging integrations remain separate from this workspace server.

## Coverage and efficiency

`config/opportunity_sources.json` and `config/target_companies.json` currently
configure 37 sources: AI organizations, public ATS APIs, remote feeds, research
institutes and government/project portals. They are discovery targets, not claims
that those organizations currently hire or sponsor freshers.

Polling uses conditional HTTP requests, bounded concurrency, response-size
limits, public-host/redirect validation, a persistent source cache, duplicate URL
suppression and backoff after failures. Board searches rotate through bounded
batches of profile roles. The API caches assessments by content, profile and
minute so filter changes do not repeatedly parse unchanged requirements.

Lever requirements lists, Greenhouse content, Ashby descriptions, JSON-LD
JobPosting records and relevant official HTML/PDF notices are supported.
JavaScript-only pages without accessible structured data may require a future
adapter. Source health distinguishes errors, empty responses, unchanged data and
partial results. New sites can be added to the source registry.

## Current audit and verification

The existing 332-row ledger was reclassified into **23 profile matches, 95 review
records and 214 exclusions**. Public vacancy verification is shown separately
from matching the candidate's requirements. Sixty-three older contacts labelled
VERIFIED without source evidence were relabelled NEEDS_SOURCE; they were not
deleted. Backups are in `artifacts/fresher_rebuild_20261029`.

The live source attempt returned connection errors for all 37 sources and
captured no new vacancies. These errors are saved in Source Health. New hiring,
contact and sponsorship claims have therefore not been verified online in this
session. Coverage is bounded by the configured sources and their accessibility.

Automated tests cover experience traps, degree restrictions, preferred clauses,
remote geography, sponsorship, source parsing/caching, provenance preservation,
default filtering, saved items, pagination, escaping and snapshot fallback. Local
HTTP checks returned 200 for the redesigned page and the match, review, excluded,
remote, overview and discovery endpoints. Browser visual inspection was not
available through the connected computer-use tools.

## Hosted deployment

The Firebase bundle is updated locally. Publishing remains blocked by the expired
Firebase login encountered during the previous repair. After authenticating:

```powershell
Set-Location 'D:\DATA_SCIENCE2.0\Projects\Job_MCP\firebase_deploy'
firebase login --reauth
firebase deploy --only hosting --project samvaad-ai-db3a1
```

Firebase Hosting serves snapshots; continuous discovery requires the running
Python backend. The interface labels the two modes distinctly. The existing
hosted access gate has been preserved.

Refresh the hosted snapshot from the project root:

```powershell
python -c "from scratch.sync_firebase_data import sync_jobs; sync_jobs()"
```

Run the frontend checks with `node tests/workspace.test.cjs`. Python tests live
in `tests/`, including `test_fresher_policy.py`, `test_evidence_discovery.py` and
`test_opportunity_data.py`.
