@echo off
REM Stops AshFlyer (window or background): all apps + the internet tunnel.
REM Also stops the keep-running loop (AshFlyer_AutoStart.vbs), so AshFlyer stays stopped until you start it again.
REM Finds them by command line (run_all.py / BP_Portal) AND by the ports they use, then stops each whole process tree.
echo Stopping AshFlyer...
if not exist "%~dp0backend\data" mkdir "%~dp0backend\data"
echo stop> "%~dp0backend\data\ashflyer.stop"
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='wscript.exe' OR Name='cscript.exe'\" | Where-Object { $_.CommandLine -like '*AshFlyer_AutoStart.vbs*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "$ids = @();" ^
  "$ids += Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*BP_Portal*' -or $_.CommandLine -like '*run_all.py*' } | ForEach-Object { $_.ProcessId };" ^
  "foreach ($p in 5000,5050,5100,8000,8800) { $ids += Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $_.OwningProcess } };" ^
  "foreach ($id in ($ids | Where-Object { $_ -gt 4 } | Sort-Object -Unique)) { taskkill /PID $id /T /F 2>$null | Out-Null };" ^
  "Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue"
echo AshFlyer stopped. Start it again with run_all.bat (window) or AshFlyer_AutoStart.vbs (background).
pause
