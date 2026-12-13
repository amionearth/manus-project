@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Cognimemory - Install
cd /d "%~dp0.."
set "ROOT=%CD%"
set "VENV=%ROOT%\.venv"
set "PY=%VENV%\Scripts\python.exe"
set "LOG=%ROOT%\logs\install.log"
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"
echo ==== install started %DATE% %TIME% ====>>"%LOG%"

echo.
echo  Cognimemory - automatic installation
echo  Project folder: %ROOT%
echo  ------------------------------------------------------------------
echo  This takes a while the first time (it downloads Python packages).
echo  Every step is written to logs\install.log
echo.

rem ------------------------------------------------------------------ 1. Windows
for /f "tokens=4-5 delims=. " %%i in ('ver') do set "WINVER=%%i.%%j"
if not "%WINVER%"=="10.0" (
  echo [WARN] This script is tested on Windows 10 and 11. Detected version %WINVER%.
)
echo [1/21] Windows version %WINVER% detected.

rem ------------------------------------------------------- 2-4. Python / Node
set "PYEXE="
for %%P in (py python) do (
  if not defined PYEXE (
    where %%P >nul 2>nul && (
      %%P -c "import sys;sys.exit(0 if sys.version_info[:2]>=(3,10) else 1)" >nul 2>nul && set "PYEXE=%%P"
    )
  )
)
if not defined PYEXE (
  echo.
  echo [ERROR] Python 3.10 or newer was not found.
  echo         Install it from https://www.python.org/downloads/windows/
  echo         Tick "Add python.exe to PATH" in the installer, then run this file again.
  echo [ERROR] Python missing>>"%LOG%"
  pause
  exit /b 1
)
for /f "delims=" %%v in ('%PYEXE% -c "import sys;print(sys.version.split()[0])"') do set "PYVER=%%v"
echo [2/21] Python %PYVER% found ^(%PYEXE%^).

where node >nul 2>nul
if errorlevel 1 (
  echo.
  echo [ERROR] Node.js was not found.
  echo         Install the LTS version from https://nodejs.org/en/download and run this file again.
  echo [ERROR] Node missing>>"%LOG%"
  pause
  exit /b 1
)
for /f "delims=" %%v in ('node --version') do set "NODEVER=%%v"
echo [3/21] Node.js %NODEVER% found.
where npm >nul 2>nul
if errorlevel 1 (
  echo [ERROR] npm was not found next to Node.js. Reinstall Node.js LTS.
  pause
  exit /b 1
)
echo [4/21] npm found.

rem ------------------------------------------------------- Cloudflare Tunnel
where cloudflared >nul 2>nul
if errorlevel 1 (
  echo Cloudflared enables secure family access from outside this computer.
  echo Without it, Cognimemory remains local-only and works normally.
  where winget >nul 2>nul
  if errorlevel 1 (
    echo Install cloudflared from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
  ) else (
    set /p "CFANSWER=Install Cloudflare Tunnel now with winget? [y/N]: "
    if /i "!CFANSWER!"=="y" (
      winget install --id Cloudflare.cloudflared -e --accept-package-agreements --accept-source-agreements
      if errorlevel 1 echo [WARN] cloudflared install failed; install it later to enable remote access.
    )
  )
) else echo Cloudflare Tunnel (cloudflared) is installed.

rem --------------------------------------------------------- 5. virtual environment
if exist "%PY%" (
  echo [5/21] Python environment already exists - reusing it.
) else (
  echo [5/21] Creating the Python environment .venv ...
  %PYEXE% -m venv "%VENV%"
  if errorlevel 1 (
    echo [ERROR] Could not create the virtual environment.
    pause
    exit /b 1
  )
)

rem ------------------------------------------------------ 6. Python dependencies
echo [6/21] Installing Python packages (torch first, then requirements.txt) ...
"%PY%" -m pip install --upgrade pip --quiet >>"%LOG%" 2>&1
"%PY%" -m pip install "torch==2.15.0+cpu" "torchaudio==2.11.1+cpu" --index-url https://download.pytorch.org/whl/cpu --quiet >>"%LOG%" 2>&1
"%PY%" -m pip install -r "%ROOT%\requirements.txt" --quiet >>"%LOG%" 2>&1
if errorlevel 1 (
  echo.
  echo [ERROR] Installing Python packages failed. See logs\install.log for the reason.
  pause
  exit /b 1
)
echo       Python packages installed.

rem ---------------------------------------------------- 7. frontend dependencies
if exist "%ROOT%\frontend\node_modules\next" (
  echo [7/21] Frontend packages already installed - skipping.
) else (
  echo [7/21] Installing frontend packages ...
  pushd "%ROOT%\frontend"
  call npm install --no-audit --no-fund >>"%LOG%" 2>&1
  if errorlevel 1 (
    popd
    echo [ERROR] npm install failed. See logs\install.log
    pause
    exit /b 1
  )
  popd
)

rem ------------------------------------------------------------- 8. folders
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"
if not exist "%ROOT%\data" mkdir "%ROOT%\data"
if not exist "%LOCALAPPDATA%\Cognimemory\data" mkdir "%LOCALAPPDATA%\Cognimemory\data"
echo [8/21] Folders ready. User data lives in %LOCALAPPDATA%\Cognimemory\data

rem ------------------------------------------- 9-11. database, migrations, config
if not exist "%ROOT%\config.yaml" (
  if exist "%ROOT%\config.example.yaml" (
    echo [9/21] No config.yaml - creating it from the template.
    copy /y "%ROOT%\config.example.yaml" "%ROOT%\config.yaml" >nul
  )
)
if not exist "%ROOT%\.env" if exist "%ROOT%\.env.example" copy /y "%ROOT%\.env.example" "%ROOT%\.env" >nul
echo [9/21] Initialising the database ...
pushd "%ROOT%\backend"
"%PY%" -m comem init >>"%LOG%" 2>&1
if errorlevel 1 (
  popd
  echo [ERROR] Database initialisation failed. See logs\install.log
  pause
  exit /b 1
)
popd
echo [10/21] Database schema is at version 3 (migrations run automatically at start-up).
echo [11/21] Configuration found at config.yaml

rem ---------------------------------------------------------- 12. validate config
"%PY%" "%ROOT%\scripts\validate_config.py"
if errorlevel 1 (
  echo [ERROR] The configuration is not valid - see the messages above.
  pause
  exit /b 1
)
echo [12/21] Configuration validated.

rem ---------------------------------------- 13-15. hardware, runtimes, models
"%PY%" "%ROOT%\scripts\detect_hardware.py"
echo [13/21] Hardware detected.
"%PY%" "%ROOT%\scripts\check_models.py" --status
set "MODELS_OK=%ERRORLEVEL%"
echo [14/21] Model runtime checked.
echo [15/21] Installed AI models listed above.

rem ------------------------------------------------------- 16-17. model download
if "%MODELS_OK%"=="0" goto models_done
echo.
echo  The conversational model needs Ollama plus a 2 GB download.
echo  Speech, face and memory models are already included in the AI folder.
set /p "ANSWER= Download the language model now? [y/N]: "
if /i not "%ANSWER%"=="y" goto models_skip
where ollama >nul 2>nul
if errorlevel 1 (
  echo [WARN] Ollama is not installed. Get it from https://ollama.com/download
  echo        then run: ollama pull lfm3-omni
  echo [WARN] Ollama missing - model download deferred>>"%LOG%"
) else (
  echo        Downloading - this can take several minutes ...
  ollama pull lfm3-omni
)
goto models_done
:models_skip
echo        Skipped. Ask Memory will use the built-in rule engine until it is installed.
:models_done
"%PY%" "%ROOT%\scripts\check_models.py" --verify
echo [17/21] Model files verified.

rem ------------------------------------------------------- 18. backend health
echo [18/21] Starting the backend briefly to check it ...
pushd "%ROOT%\backend"
start "" /B "%PY%" -m comem serve --port 8770 >>"%LOG%" 2>&1
popd
"%PY%" "%ROOT%\scripts\wait_for.py" http://127.0.0.1:8770/api/health 90
if errorlevel 1 (
  echo [ERROR] The backend did not answer. See logs\backend.log
  taskkill /F /FI "WINDOWTITLE eq Cognimemory*" >nul 2>&1
  pause
  exit /b 1
)
echo       Backend answered correctly.
"%PY%" "%ROOT%\scripts\stop_services.py"
echo       Backend stopped again.

rem --------------------------------------------------------- 19. frontend build
echo [19/21] Building the web application (a few minutes) ...
pushd "%ROOT%\frontend"
call npm run build >>"%LOG%" 2>&1
if errorlevel 1 (
  popd
  echo [ERROR] The web application build failed. See logs\install.log
  pause
  exit /b 1
)
popd
echo       Web application built.

rem --------------------------------------------------------- 20. desktop shortcut
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\make_shortcut.ps1"
echo [20/21] Desktop shortcut "Cognimemory" created.

rem ------------------------------------------------------------ 21. summary
echo [21/21] Done.
echo.
echo  ------------------------------------------------------------------
echo   Installation finished.
echo   Start Cognimemory with the desktop shortcut "Cognimemory",
echo   or double-click scripts\launch.bat.
  echo   Data folder: %LOCALAPPDATA%\Cognimemory\data
  echo   Quick Tunnel provides a temporary HTTPS family URL by default.
  echo   For a permanent hostname, follow the 5 setup notes in .env.example.
  echo   Keep the tunnel config and credentials in %USERPROFILE%\.cloudflared, never in Git.
  echo  ------------------------------------------------------------------
echo ==== install finished %DATE% %TIME% ====>>"%LOG%"
pause
exit /b 0


