@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Cognimemory - Uninstall
cd /d "%~dp0.."
set "ROOT=%CD%"
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "DATA=%LOCALAPPDATA%\Cognimemory\data"

echo.
echo  Cognimemory uninstall
echo  ------------------------------------------------------------------
echo  This removes the desktop shortcut, the Python environment and the
echo  installed web packages. Your memories, photos and recordings are
echo  NOT deleted unless you explicitly ask for it below.
echo.
set /p "CONFIRM= Continue? [y/N]: "
if /i not "!CONFIRM!"=="y" (
  echo Cancelled.
  pause
  exit /b 0
)

echo Stopping services ...
if exist "%PY%" ("%PY%" "%ROOT%\scripts\stop_services.py")

echo Removing the desktop shortcut ...
powershell -NoProfile -Command "Remove-Item -LiteralPath ([Environment]::GetFolderPath('Desktop') + '\Cognimemory.lnk') -ErrorAction SilentlyContinue"

echo Removing the Python environment ...
if exist "%ROOT%\.venv" rmdir /s /q "%ROOT%\.venv"

set /p "NODEMODS= Also remove the web packages (frontend\node_modules)? [y/N]: "
if /i "!NODEMODS!"=="y" if exist "%ROOT%\frontend\node_modules" rmdir /s /q "%ROOT%\frontend\node_modules"

echo.
echo Your data is still at:
echo   %DATA%
echo (database, original photos, voice recordings, transcripts, backups)
echo.
set /p "WIPE= DELETE all of this data permanently? Type DELETE to confirm: "
if "!WIPE!"=="DELETE" (
  if exist "%DATA%" rmdir /s /q "%DATA%"
  echo All Cognimemory data deleted.
) else (
  echo Data kept.
)

echo.
echo Uninstall finished. You can now delete the program folder %ROOT% if you wish.
pause
exit /b 0
