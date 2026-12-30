@echo off
setlocal
cd /d "%~dp0" || exit /b 1
git branch --show-current | findstr /x main >nul || exit /b 1
git pull --ff-only origin main || exit /b 1
".venv\Scripts\python.exe" -X utf8 -m motionforge.studio.dreamina_update
exit /b %errorlevel%
