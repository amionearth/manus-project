@echo off
setlocal
cd /d "%~dp0.."
echo Stopping Cognimemory (backend, web server, phone tunnel) ...
".venv\Scripts\python.exe" "scripts\stop_services.py"
echo Done.
timeout /t 3 >nul
exit /b 0
