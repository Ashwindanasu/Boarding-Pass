@echo off
REM AshFlyer: stop starting automatically with Windows.
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AshFlyer.lnk" 2>nul
echo AshFlyer will no longer start with Windows.
pause
