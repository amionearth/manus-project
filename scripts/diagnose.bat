@echo off
setlocal EnableExtensions
title Cognimemory - Diagnose
cd /d "%~dp0.."
set "ROOT=%CD%"
set "PY=%ROOT%\.venv\Scripts\python.exe"
for /f "tokens=2 delims==" %%I in ('wmic os get localdatetime /value') do set "TS=%%I"
set "REPORT=%ROOT%\logs\diagnostic_%TS:~0,8%_%TS:~8,4%.txt"

echo Writing diagnostic report to %REPORT% ...
(
echo Cognimemory diagnostic report
echo Generated: %DATE% %TIME%
echo Project folder: %ROOT%
echo.

echo --- Python
if exist "%PY%" ("%PY%" -c "import sys;print(sys.version)") else (echo MISSING: .venv\Scripts\python.exe)
echo.
echo --- Node.js
where node 2>nul && node --version || echo MISSING: node
where npm 2>nul && call npm --version || echo MISSING: npm
echo.
echo --- Virtual environment packages
if exist "%PY%" "%PY%" -m pip list --disable-pip-version-check 2>nul
echo.
echo --- Frontend dependencies
if exist "%ROOT%\frontend\node_modules\next" (echo installed) else (echo MISSING: run install.bat)
echo.
echo --- Configuration and database
if exist "%PY%" "%PY%" "%ROOT%\scripts\validate_config.py"
echo.
echo --- AI models
if exist "%PY%" "%PY%" "%ROOT%\scripts\check_models.py" --status
echo.
echo --- Hardware
if exist "%PY%" "%PY%" "%ROOT%\scripts\detect_hardware.py"
echo.
echo --- Ollama
where ollama 2>nul || echo Ollama is not installed
echo.
echo --- Ports
netstat -ano -p TCP | findstr ":8770 :8771 :3000"
echo.
echo --- Phone pairing tunnel
tasklist /fi "imagename eq cloudflared.exe" | findstr /i cloudflared || echo cloudflared not running
echo.
echo --- Recent backend log ^(last 25 lines^)
if exist "%ROOT%\logs\backend.log" powershell -NoProfile -Command "Get-Content '%ROOT%\logs\backend.log' -Tail 25"
echo.
echo --- Recent launcher log
if exist "%LOCALAPPDATA%\Cognimemory\logs\launcher.log" powershell -NoProfile -Command "Get-Content '%LOCALAPPDATA%\Cognimemory\logs\launcher.log' -Tail 15"
) > "%REPORT%" 2>&1

type "%REPORT%"
echo.
echo Report saved to %REPORT%
start "" notepad "%REPORT%"
exit /b 0
