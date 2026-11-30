@echo off
setlocal
cd /d "%~dp0"
:check
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
  py -3 -B companion\setup_launcher.py
  goto result
)
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
  python -B companion\setup_launcher.py
  goto result
)
echo Azeroth Chronicle needs Python 3.9 or newer.
choice /M "Open the official Python installer"
if errorlevel 2 exit /b 1
start "" https://www.python.org/downloads/windows/
echo After installing Python, press a key to check again.
pause >nul
goto check
:result
if errorlevel 1 (
  pause
  exit /b 1
)
