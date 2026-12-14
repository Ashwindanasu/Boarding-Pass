@echo off
REM AshFlyer: start automatically when Windows starts (backend + tunnel + Cloudflare link).
REM Double-click this file once. To stop auto start: double-click Remove_AutoStart.bat
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\AshFlyer.lnk');" ^
  "$s.TargetPath = '%~dp0AshFlyer_AutoStart.vbs'; $s.WorkingDirectory = '%~dp0'; $s.Description = 'Start AshFlyer';" ^
  "$s.IconLocation = '%SystemRoot%\System32\shell32.dll,13'; $s.Save()"
if errorlevel 1 (
  echo Could not add AshFlyer to Windows start.
) else (
  echo Done. AshFlyer will start by itself every time you log in to Windows.
)
pause
