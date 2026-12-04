# Phase 0 evidence and checkpoint

## Scope

Application behavior is unchanged. Added diagnostic scripts, offline diagnostic
tests, explicit pytest discovery under `tests/`, and `.gitignore` entries for
secrets, databases, browser sessions, resumes, and local artifacts. Existing CRLF
application files were not rewritten. `.env`, `.ssh_keys/`, and
`google_compute_engine.txt` were not opened. No application, email, or message was
submitted; the app, scheduler, bot, and applier were never started.

## Verified observations

- `modules/job_scout.py:52`: JobSpy default sources omit Naukri; description
  flags are not supplied. Lines 79–85 stringify potentially missing values.
- `modules/job_scout.py:195`: dork ingestion assigns a fixed location and
  `Within last 24 hours`; the description is a search snippet.
- `db/database.py:78`: serialization inserts fabricated skill matches when none
  exist; line 89 substitutes `Recently` for a missing date.
- `db/database.py:242`: rediscovery can overwrite status/application counters.
- `modules/job_policy.py:143`: a mentoring clause can suppress experience
  extraction. Pure-function probe: `3 years of Python experience, mentor interns.`
  is incorrectly eligible with no minimum.
- `modules/job_policy.py:159`: explicit entry words override extracted minimums.
  The exact separate-sentence example `Minimum 5 years of Python experience
  required. You will mentor interns.` **was rejected** in this version; do not
  claim that every variant reproduces the bypass. The singular/plural distinction
  and clause boundaries matter.
- `modules/job_policy.py:52–54`: unknown date scores 18, future date 28.5.
- Pure scorer probe: `Junior clerk` / `AI company seeks filing clerk with no
  technical duties`, empty candidate profile, unknown date, and a Lever URL
  scores 72 and is marked ready. `ai` is aliased to Generative AI and the scorer
  adds baseline/experience/friction points. This reproduced 72, not the supplied
  historical score of 81.
- `modules/browser_session.py` is absent. `modules/live_dom_applier.py:658` uses
  persistent-context launch rather than CDP attach. Phase 7 must restore the
  requested Chrome ownership behavior.
- `main.py:314` owns `record_dom_event`, not `db/database.py`. Later diagnosis
  must use the actual file.

Probe outputs: `scratch/baseline_ledger_pc.json`,
`scratch/baseline_policy_pc.json`, and five source JSON reports.
Source outcomes and installed versions: [SOURCE_HEALTH.md](SOURCE_HEALTH.md).

## Verification

`python -m pytest -q` → **9 passed in 0.22s**. Failure-path checks distinguish
swallowed transport errors from empty results, 403/406 blocks from 429 rate
limits, and login redirects from ordinary pages. Missing descriptions serialize
as JSON null. The temporary-ledger check proves the inventory leaves its bytes
unchanged. Initial fixture setup/cleanup failures were fixed before this result:
use a writable workspace directory and explicitly close SQLite connections.

`python scripts/ledger_baseline.py` → **integrity_check: ok**, 36 rows, original
SHA-256 unchanged after all diagnostics. These nine tests validate the baseline
tools only; they do not imply the unimplemented product acceptance tests pass.

## Phase gate

PC live probes cannot assess source health because the execution environment's
proxy is unreachable. VM host/username or SSH alias and project path have been
requested. The unrelated inference-VM IP in project documentation is not assumed
to be the job-discovery VM. No datacenter-block diagnosis is supported yet.

Phase 0 remains incomplete until the required PC/VM comparison is available.
The later production changes and acceptance criteria are not claimed as passing.

## Rollback

This phase has no schema or application changes to roll back. The new diagnostics,
tests, and documentation can be removed independently. Retain the backup.
Do not overwrite a running ledger with the backup; stop its writers and preserve
any subsequent application history before an operator performs a restore.
