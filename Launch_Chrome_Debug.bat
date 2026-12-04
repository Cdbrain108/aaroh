@echo off
title AutoApply-MCP :: Google Chrome Debugging Session (Port 9222)
echo ======================================================================
echo 🌐 Launching Google Chrome with Remote Debugging (Port 9222)
echo    Candidate Profile: Anuj Kesharwani (Generative AI / LLM Engineer)
echo    UserData Directory: %~dp0chrome_profile
echo ======================================================================

set CHROME_BIN=""
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set CHROME_BIN="C:\Program Files\Google\Chrome\Application\chrome.exe"
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set CHROME_BIN="C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set CHROME_BIN="%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"

if %CHROME_BIN%=="" (
    echo [ERROR] Could not find chrome.exe in standard paths.
    pause
    exit /b 1
)

echo.
echo TIP: If Chrome is already open, please close standard Chrome windows first
echo      so Google Chrome can bind to remote debugging port 9222.
echo.

start "" %CHROME_BIN% --remote-debugging-port=9222 --user-data-dir="%~dp0chrome_profile" --start-maximized "http://127.0.0.1:8000"

echo Chrome launched! Local worker can now attach to your active tabs via CDP.
echo You can now run: Run_Local_Worker.bat
timeout /t 5
