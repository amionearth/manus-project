@echo off
rem Helper used by launch.bat: runs the API server in its own window.
setlocal
set "ROOT=%~dp0.."
cd /d "%ROOT%\backend"
"%ROOT%\.venv\Scripts\python.exe" -m comem serve --port 8770 >>"%ROOT%\logs\backend.log" 2>&1
