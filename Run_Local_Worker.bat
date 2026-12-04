@echo off
title AutoApply-MCP :: Local PC Staging Worker
cd /d "%~dp0"
echo ======================================================================
echo 🤖 Starting AutoApply-MCP Local PC Staging Worker
echo    Safe Handoff: VM finds -> Telegram /approve -> PC Staging -> YOU Click Submit
echo ======================================================================
python local_worker.py --poll
pause
