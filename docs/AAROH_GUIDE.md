# Aaroh Job Research MCP — Architecture & Run Guide

## Overview
Aaroh (`aaroh/`) implements the Bengaluru/India job research workflow in Python using FastAPI, LangGraph (`SqliteCheckpointSaver`), SQLite (`db/aaroh.sqlite`), dual MCP servers (Tavily MCP + project-owned read-only Aaroh ATS MCP), Firecrawl crawl fallback, task-based LLM routing (`config/llm-routing-plan.json`), and 7-sheet Excel/CSV export & import preview.

## Quick Commands

### Research Chat

Run `python -m aaroh.app`, open `http://127.0.0.1:8090/`, and select **Research Chat**. Ask a question such as “Find GenAI roles in Bengaluru” or “Show my applied jobs.” Chat reads the original `db/jobs_ledger.sqlite` alongside the research ledger. Set `AUTOAPPLY_DB_PATH` when the original ledger lives elsewhere. **Load original profile** copies roles, skills, and locations into the profile editor for review.

Add sites from the directory, paste up to six domains or careers URLs, or ask “Scan smallest.ai/careers for ML roles.” The scanner reads public HTML and follows career links and pagination within each selected domain. It also checks linked Greenhouse, Lever, and Ashby boards. Use the source reports to see which pages were reached, which listings need review, and which sources could not be scanned. Pages that require JavaScript rendering can be researched with the existing optional Firecrawl workflow. Portal listings can be saved with **Add Portal Link**.

### 1. Synthetic No-Key Demo Website
```powershell
python -m aaroh.app --demo
```
Open `http://127.0.0.1:8090/`. Runs entirely in memory with synthetic `.example` companies and `SYNTHETIC_DEMO_PROFILE`.

### 2. Private Local Workspace
```powershell
python -m uvicorn aaroh.app:create_app --factory --host 127.0.0.1 --port 8090
```
Set `AAROH_ACCESS_TOKEN` before exposing behind a reverse proxy or TLS terminator.

### 3. Headless Worker / Scheduler
```powershell
# Offline fixture replay + workbook export
python -m aaroh.runner --once --mode fixture --export-xlsx db/aaroh-shortlist.xlsx

# Live mode (requires TAVILY_API_KEY in env for Tavily discovery; degrades cleanly to ats_only otherwise)
python -m aaroh.runner --daemon --mode live
```

### 4. Standalone MCP Servers
```powershell
python -m aaroh.mcp_servers.ats_mcp          # Read-only Greenhouse/Lever/Ashby MCP (stdio)
python -m aaroh.mcp_servers.shortlist_mcp    # Shortlist & tracker MCP (stdio, or --http)
```

### 5. Verification Suite
```powershell
pytest tests/aaroh -v
```
