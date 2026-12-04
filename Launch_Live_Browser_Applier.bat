@echo off
title AutoApply-MCP Live Desktop Browser Applier
color 0A
echo ======================================================================
echo    AutoApply-MCP: Visual Interactive DOM Browser Demonstration
echo ======================================================================
echo.
echo Launching Playwright Chromium in VISIBLE (Headed) mode on your screen...
echo You will see the robot open the ATS form, fill fields, and stage resume!
echo.
cd /d "%~dp0"
python scripts\test_visual_agent.py
echo.
echo ======================================================================
echo Execution complete. Press any key to close this window.
pause >nul
