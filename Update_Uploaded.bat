@echo off
REM AshFlyer: run this AFTER you uploaded the Update folder files to the host.
REM It remembers the current frontend as "on the host" and empties the Update folder.
chcp 65001 >nul
title AshFlyer - update uploaded
cd /d "%~dp0"
echo Did you upload ALL files from the Update folder to the host?
choice /c YN /m "Y = yes, mark as uploaded   N = no, cancel"
if errorlevel 2 goto :eof
".venv\Scripts\python.exe" tools\frontend_update.py done
pause
