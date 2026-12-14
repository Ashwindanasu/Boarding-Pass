@echo off
REM AshFlyer: one click starts everything.
REM   backend\   = the Python apps (Web Checkin / Boarding Pass, WhatsApp Sender, Flown, Settings) + api_server
REM   frontend\  = the pages (also on Cloudflare Pages). Open http://127.0.0.1:8800
REM .venv missing -> run_all.py creates it and installs the packages (first time takes a while).
chcp 65001 >nul
title AshFlyer
cd /d "%~dp0"
REM Background copy (AshFlyer_AutoStart.vbs keep-running loop) -> stop it, this window takes over
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='wscript.exe' OR Name='cscript.exe'\" | Where-Object { $_.CommandLine -like '*AshFlyer_AutoStart.vbs*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" backend\run_all.py
) else (
    python backend\run_all.py
)
if errorlevel 1 (
    echo.
    echo Something failed - see the messages above. Check that Python 3.10+ is installed and the internet is working.
)
pause
