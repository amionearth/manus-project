@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_windows.ps1"
if errorlevel 1 (
  echo Setup failed. Read the error above.
  pause
  exit /b 1
)
echo.
echo Setup complete.
pause
