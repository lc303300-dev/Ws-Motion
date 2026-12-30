@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "branch="
for /f "delims=" %%B in ('git branch --show-current') do set "branch=%%B"
if not "%branch%"=="main" (
    echo Update requires the main branch.
    exit /b 1
)
git pull --ff-only origin main || exit /b 1
".venv\Scripts\python.exe" -X utf8 -m motionforge.studio.dreamina_update
exit /b %errorlevel%
