@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
py -3.12 start_web.py %*
if errorlevel 1 (
  echo Check Python 3.12 and internet for first setup. See README.md.
  pause
  exit /b 1
)
