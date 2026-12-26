@echo off
setlocal
pushd "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -E -s -B main.py
) else (
  ".venv\Scripts\python.exe" -E -s -B main.py
)
if errorlevel 1 pause
popd
