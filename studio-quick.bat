@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  ".venv\Scripts\python.exe" -X utf8 -m motionforge quick open
) else (
  ".venv\Scripts\python.exe" -X utf8 -m motionforge quick %*
)
exit /b %errorlevel%
