@echo off
REM AshFlyer: upload the frontend folder to Cloudflare Pages (run this after you change a page).
REM Your site: https://ashflyer.pages.dev
chcp 65001 >nul
title AshFlyer - upload frontend
cd /d "%~dp0"
".venv\Scripts\python.exe" backend\cloud_link.py pages
pause
