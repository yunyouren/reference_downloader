@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.10 or newer from python.org, then run Setup.cmd again.
  pause
  exit /b 1
)
py -3 -c "import sys; sys.exit(sys.version_info.__lt__((3,10)))"
if errorlevel 1 goto failed
py -3 -m venv .venv
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info.__lt__((3,10)))"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -e ".[all]"
if errorlevel 1 goto failed
echo Setup complete. Double-click Start GUI.cmd to start.
pause
exit /b 0
:failed
echo Setup failed. Check Python version and the error above. Existing environment was preserved.
pause
exit /b 1
