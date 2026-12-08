@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Install dependencies first. See README.md.
  exit /b 1
)
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m newcoin gui
