@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" (
  "%PY%" -m motionforge studio --detach %*
) else (
  echo Run py -3.11 -m venv .venv then .venv\Scripts\python.exe -m pip install -e .
  exit /b 1
)
