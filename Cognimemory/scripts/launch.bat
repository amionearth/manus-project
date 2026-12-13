@echo off
setlocal EnableExtensions
rem ---------------------------------------------------------------
rem  Cognimemory launcher.
rem  Nothing is shown: the servers run hidden in the background and
rem  only the app window opens. Errors go to logs\launch.log and, if
rem  the start fails, a small message box.
rem ---------------------------------------------------------------
cd /d "%~dp0.."
set "ROOT=%CD%"
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"

rem Load only safe runtime settings from the private, gitignored .env file.
if exist "%ROOT%\.env" for /f "usebackq tokens=1,* delims==" %%A in ("%ROOT%\.env") do (
  if "%%A"=="PUBLIC_BASE_URL" set "PUBLIC_BASE_URL=%%B"
  if "%%A"=="CLOUDFLARE_TUNNEL_NAME" set "CLOUDFLARE_TUNNEL_NAME=%%B"
  if "%%A"=="COMEM_DATA_DIR" set "COMEM_DATA_DIR=%%B"
)

if not defined CM_HIDDEN (
  start "" /b wscript.exe "%~dp0run_hidden.vbs" "%~f0"
  exit /b 0
)

set "LOG=%ROOT%\logs\launch.log"
echo [%DATE% %TIME%] launch requested >>"%LOG%"

if not exist "%PY%" (
  echo [%DATE% %TIME%] not installed: no venv at %PY% >>"%LOG%"
  call :fail "Cognimemory is not installed yet. Please run scripts\install.bat once."
  exit /b 1
)

rem --- backend: reuse it if it is already healthy ---------------------------
"%PY%" "%ROOT%\scripts\wait_for.py" http://127.0.0.1:8770/api/health 2 >nul 2>&1
if not errorlevel 1 goto backend_ready
echo [%DATE% %TIME%] starting the backend >>"%LOG%"
start "" /b wscript.exe "%ROOT%\scripts\run_hidden.vbs" "%ROOT%\scripts\_start_backend.bat"
"%PY%" "%ROOT%\scripts\wait_for.py" http://127.0.0.1:8770/api/health 120
if errorlevel 1 (
  echo [%DATE% %TIME%] ERROR: backend did not start >>"%LOG%"
  call :fail "The local service did not start. Please run scripts\diagnose.bat and check logs\backend.log."
  exit /b 1
)
:backend_ready

rem --- frontend -------------------------------------------------------------
"%PY%" "%ROOT%\scripts\wait_for.py" http://127.0.0.1:3000/login 2 >nul 2>&1
if not errorlevel 1 goto web_ready
if not exist "%ROOT%\frontend\.next\BUILD_ID" (
  echo [%DATE% %TIME%] building the web application >>"%LOG%"
  pushd "%ROOT%\frontend"
  call npm run build >>"%LOG%" 2>&1
  popd
)
echo [%DATE% %TIME%] starting the web application >>"%LOG%"
start "" /b wscript.exe "%ROOT%\scripts\run_hidden.vbs" "%ROOT%\scripts\_start_web.bat"
"%PY%" "%ROOT%\scripts\wait_for.py" http://127.0.0.1:3000/login 120
if errorlevel 1 (
  echo [%DATE% %TIME%] ERROR: web application did not start >>"%LOG%"
  call :fail "The app window could not start. Please run scripts\diagnose.bat and check logs\frontend.log."
  exit /b 1
)
:web_ready

rem --- public family access: supervisor auto-restarts an interrupted tunnel --
echo [%DATE% %TIME%] starting Cloudflare tunnel supervisor >>"%LOG%"
start "" /b powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%ROOT%\scripts\tunnel-supervisor.ps1" -Root "%ROOT%"
timeout /t 4 /nobreak >nul
"%PY%" "%ROOT%\scripts\wait_for_public.py" --seconds 40 >>"%LOG%" 2>&1

rem --- open it like an app window -------------------------------------------
powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%ROOT%\scripts\open_app_window.ps1"
echo [%DATE% %TIME%] app window opened >>"%LOG%"
exit /b 0

:fail
rem show a message box without a terminal window
echo %~1 >"%ROOT%\logs\last_error.txt"
powershell -NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show((Get-Content -Raw '%ROOT%\logs\last_error.txt'),'Cognimemory','OK','Warning') | Out-Null"
exit /b 1
