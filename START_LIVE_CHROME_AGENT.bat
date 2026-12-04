@echo off
title Aaroh :: Live Personal Chrome Agent Launcher
color 0B
echo ======================================================================
echo    Aaroh :: Live Desktop Personal Chrome Agent
echo    Candidate: Anuj Kesharwani (B.Tech AI 2024 / GenAI Engineer)
echo ======================================================================
echo.

cd /d "%~dp0"

:: 1. Find Google Chrome Binary
set CHROME_BIN=""
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set CHROME_BIN="C:\Program Files\Google\Chrome\Application\chrome.exe"
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set CHROME_BIN="C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set CHROME_BIN="%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"

if %CHROME_BIN%=="" (
    echo [ERROR] Google Chrome could not be found. Please ensure Chrome is installed.
    pause
    exit /b 1
)

:: 2. Sync Personal Chrome Logins into Automation Profile (LinkedIn, Google, Naukri, Indeed)
set "PERSONAL_DATA=%LOCALAPPDATA%\Google\Chrome\User Data\Default"
set "TARGET_DATA=%~dp0chrome_profile\Default"

if not exist "%TARGET_DATA%" (
    echo [1/4] Syncing your personal Chrome logins ^(Google, LinkedIn, Naukri, Indeed^)...
    mkdir "%TARGET_DATA%" >nul 2>&1
    mkdir "%TARGET_DATA%\Network" >nul 2>&1
    if exist "%PERSONAL_DATA%\Preferences" copy /y "%PERSONAL_DATA%\Preferences" "%TARGET_DATA%\" >nul 2>&1
    if exist "%PERSONAL_DATA%\Login Data" copy /y "%PERSONAL_DATA%\Login Data" "%TARGET_DATA%\" >nul 2>&1
    if exist "%PERSONAL_DATA%\Web Data" copy /y "%PERSONAL_DATA%\Web Data" "%TARGET_DATA%\" >nul 2>&1
    if exist "%PERSONAL_DATA%\Network\Cookies" copy /y "%PERSONAL_DATA%\Network\Cookies" "%TARGET_DATA%\Network\" >nul 2>&1
    echo       Personal logins and cookies synced successfully!
) else (
    echo [1/4] Personal Chrome profile ready with saved sessions.
)

:: 3. Ensure FastAPI server is running on port 8000
echo [2/4] Ensuring Aaroh API daemon is running on http://127.0.0.1:8000...
start /b python -m uvicorn main:app --host 127.0.0.1 --port 8000 > nul 2>&1
timeout /t 1 /nobreak >nul

:: 4. Launch Personal Chrome with Remote Debugging Port (9222)
echo [3/4] Launching YOUR Personal Chrome window with Live Debugging (Port 9222)...
echo       Profile: %~dp0chrome_profile
start "" %CHROME_BIN% --remote-debugging-port=9222 --remote-allow-origins=* --user-data-dir="%~dp0chrome_profile" --start-maximized "http://127.0.0.1:8000"

echo [4/4] Starting Local Staging Worker in this window...
echo.
echo ======================================================================
echo  READY!
echo  1. Your Chrome browser is open with all your personal accounts.
echo  2. Click 'Live Apply in Chrome' on any job or paste any job URL!
echo  3. Watch the robot fill the form live inside your Chrome window!
echo  4. Review the prefilled form and click the final 'Submit' button!
echo ======================================================================
echo.
python -u local_worker.py --poll
pause
