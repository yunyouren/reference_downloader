@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -m gui
  if errorlevel 1 pause
  exit /b
)
echo Please run Setup.cmd first. Python 3.10 or newer is required.
pause
exit /b 1
