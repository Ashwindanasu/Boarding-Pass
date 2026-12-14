@echo off
REM AshFlyer: fill the Update folder with ONLY the frontend files changed since the last upload.
REM (run_all.bat also does this by itself every few seconds while AshFlyer is running.)
chcp 65001 >nul
title AshFlyer - make update
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\frontend_update.py build
echo.
if exist "Update" start "" "Update"
pause
