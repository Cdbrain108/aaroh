# Source Health — Phase 0 Verified Cross-Host Baseline

Measured: 26 October 2026.
Local Host: Windows 11 (Python 3.12.10, python-jobspy 1.3.0, ddgs 9.16.0, duckduckgo-search 8.1.1, IP: 49.37.129.215)
Cloud VM: Oracle Cloud Ubuntu (Python 3.12.3, python-jobspy 1.4.1, duckduckgo-search 8.1.1, IP: 80.225.230.194)

| Source | PC Execution (Residential IP) | VM Execution (Datacenter IP) | Verified Status & Notes |
| :--- | :--- | :--- | :--- |
| **Indeed** | WORKS (2 rows, full JDs 2.3KB-5.5KB) | WORKS (2 rows returned) | `country_indeed='india'` required; full descriptions extracted. |
| **Naukri** | WORKS (2 rows, 5.5KB JD with `fetch_description=True`) | WORKS (2 rows returned) | Native `experience_range` available ("8-12 Yrs", "0-2 Yrs"). |
| **LinkedIn** | WORKS (2 rows, 6.7KB-7.9KB JDs, true date) | WORKS (2 rows returned) | `fetch_description=True` extracts full markdown requisition. |
| **Glassdoor** | WORKS (1 row returned) | WORKS (2 rows returned) | Returns active postings without challenge on both hosts. |
| **Google Jobs**| EMPTY / Query-dependent | EMPTY / Rate-sensitive | Needs specific role & location syntax to yield structured records. |
| **DuckDuckGo Dorks** | WORKS (`ddgs` / `duckduckgo_search`) | FAILS silently on VM | VM lacked `ddgs` module; `duckduckgo_search` present but import was mismatched. |

### Key Extraction Discoveries for Subsequent Phases
1. **Naukri Works via JobSpy**: `jobapi/v3/search` is active on both residential and Oracle VM IPs. Passing `fetch_description=True` fetches the entire JD body, and `experience_range` provides explicit qualification facts without heuristic guessing.
2. **LinkedIn Fetch Description**: Must use `fetch_description=True` (or modern alias) so JDs are not reduced to 4-character stubs.
3. **Database Date & Description Integrity**: 17 of 36 legacy ledger rows have short descriptions and 11 have `"Within last 24 hours"`. Phase 1 shared ingestion service (`modules/ingest.py`) will require real descriptions and ISO UTC dates before staging to `READY_TO_APPLY`.
