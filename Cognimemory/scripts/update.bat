@echo off
setlocal EnableExtensions
title Cognimemory - Update
cd /d "%~dp0.."
set "ROOT=%CD%"
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "LOG=%ROOT%\logs\update.log"

echo Updating Cognimemory ...
echo ==== update started %DATE% %TIME% ====>>"%LOG%"

if not exist "%PY%" (
  echo [ERROR] Cognimemory is not installed. Run scripts\install.bat first.
  pause
  exit /b 1
)

echo [1/6] Stopping running services ...
"%PY%" "%ROOT%\scripts\stop_services.py"

echo [2/6] Backing up the database before any migration ...
pushd "%ROOT%\backend"
"%PY%" -m comem backup
popd

echo [3/6] Fetching source updates ...
if exist "%ROOT%\.git" (
  git -C "%ROOT%" pull --ff-only
  if errorlevel 1 echo [WARN] git pull did not complete - continuing with the current source.
) else (
  echo       This folder is not a git checkout - copy the new files over it instead.
)

echo [4/6] Updating Python packages ...
"%PY%" -m pip install -r "%ROOT%\requirements.txt" --quiet >>"%LOG%" 2>&1
if errorlevel 1 echo [WARN] Some Python packages could not be updated - see logs\update.log

echo [5/6] Updating and rebuilding the web application ...
pushd "%ROOT%\frontend"
call npm install --no-audit --no-fund >>"%LOG%" 2>&1
call npm run build >>"%LOG%" 2>&1
if errorlevel 1 (
  popd
  echo [ERROR] The web build failed. See logs\update.log. Your data is untouched.
  pause
  exit /b 1
)
popd

echo [6/6] Re-checking the database and models ...
pushd "%ROOT%\backend"
"%PY%" -m comem init >>"%LOG%" 2>&1
popd
"%PY%" "%ROOT%\scripts\validate_config.py"

echo.
echo Update finished. Changed components: Python packages, web application, database schema.
echo Your memories in %LOCALAPPDATA%\Cognimemory\data were not touched.
echo ==== update finished %DATE% %TIME% ====>>"%LOG%"
pause
exit /b 0
