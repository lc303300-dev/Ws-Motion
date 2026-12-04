@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
if "%~1"=="" (
  start "MotionForge Studio Lite" /D "%~dp0" "%PY%" -m motionforge studio --port 8765
) else (
  start "MotionForge Studio Lite" /D "%~dp0" "%PY%" -m motionforge studio "%~1" --port 8765
)
