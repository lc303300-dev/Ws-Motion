@echo off
setlocal
cd /d "%~dp0"
set "PYW=.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
if "%~1"=="" (
  start "" /D "%~dp0" "%PYW%" -m motionforge studio --port 8765
) else (
  start "" /D "%~dp0" "%PYW%" -m motionforge studio "%~1" --port 8765
)
