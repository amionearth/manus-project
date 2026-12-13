@echo off
rem Helper used by launch.bat: runs the Next.js web server in its own window.
setlocal
set "ROOT=%~dp0.."
cd /d "%ROOT%\frontend"
call npm run start >>"%ROOT%\logs\frontend.log" 2>&1
