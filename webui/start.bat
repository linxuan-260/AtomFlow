@echo off
rem AtomFlow Research Assistant Web UI launcher (listens on 127.0.0.1:8765 only)
setlocal
cd /d "%~dp0"
if not exist "logs" mkdir "logs"
where python >nul 2>nul
if errorlevel 1 (
  echo [AtomFlow WebUI] python not found in PATH. Install Python 3.10+ and add it to PATH.
  pause
  exit /b 1
)
start "AtomFlow WebUI" /min cmd /c "python run_webui.py >> logs\webui.log 2>&1"
exit /b 0
