@echo off
title AutoApply-MCP :: Candidate One-Time Portal Login
echo ======================================================================
echo 🔑 One-Time Login Setup in Persistent Chrome Profile
echo    This opens LinkedIn, Naukri, and Indeed in your AutoApply profile.
echo    Log in to each site ONCE. All session cookies will persist in ./chrome_profile.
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

start "" %CHROME_BIN% --remote-debugging-port=9222 --user-data-dir="%~dp0chrome_profile" --start-maximized "https://www.linkedin.com/login" "https://www.naukri.com/nlogin/login" "https://secure.indeed.com/auth"
echo Portals opened. Log in to each site, then close Chrome or leave it open for local_worker.
