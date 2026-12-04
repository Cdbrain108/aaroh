@echo off
title AutoApply-MCP :: Continuous Live Job Scout & Sync
cd /d "%~dp0"
echo ======================================================================
echo  AutoApply-MCP: Continuous jobs, walk-ins, web and hiring-news discovery
echo  Candidate: Anuj Kesharwani (0-1 YOE AI Engineer)
echo  Uses saved roles, sources and polling intervals; rechecks old vacancies
echo ======================================================================
python scripts/continuous_scout.py --no-alerts --publish
pause

