@echo off
setlocal
title Cognimemory - Cloudflare Tunnel
cd /d "%~dp0.."

rem ---------------------------------------------------------------------------
rem  Cognimemory can be reached from outside this computer through a Cloudflare
rem  Tunnel. The tunnel only forwards traffic to this computer: the database,
rem  photos and recordings stay on disk here. Every visitor still signs in with
rem  their own family account, and the backend checks permissions on every call.
rem ---------------------------------------------------------------------------

set CLOUDFLARED=cloudflared
where cloudflared >nul 2>nul
if errorlevel 1 (
  if exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" set CLOUDFLARED="%ProgramFiles(x86)%\cloudflared\cloudflared.exe"
  if exist "%ProgramFiles%\cloudflared\cloudflared.exe" set CLOUDFLARED="%ProgramFiles%\cloudflared\cloudflared.exe"
)

%CLOUDFLARED% --version >nul 2>nul
if errorlevel 1 (
  echo Cloudflared is not installed.
  echo Install it with:  winget install --id Cloudflare.cloudflared
  echo Then run this file again.
  pause
  exit /b 1
)

echo Checking that Cognimemory is running on http://localhost:3000 ...
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 http://localhost:3000/login; Write-Output ('App status: ' + $r.StatusCode) } catch { Write-Output 'App is not reachable on port 3000. Start Cognimemory with launch.bat first.' }"

echo.
echo Choose how to open the tunnel:
echo   1  Quick tunnel (temporary https link, changes every start - good for a test)
echo   2  Named tunnel (fixed address like memory.yourdomain.com - needs a Cloudflare account)
echo.
set /p MODE=Enter 1 or 2:

if "%MODE%"=="1" goto quick
if "%MODE%"=="2" goto named
echo Nothing chosen, closing.
pause
exit /b 1

:quick
echo.
echo Starting a temporary tunnel. Keep this window open while family members are connected.
echo Copy the https://...trycloudflare.com link that appears below and send it to your family.
echo.
%CLOUDFLARED% tunnel --url http://localhost:3000
goto end

:named
echo.
if not exist "%USERPROFILE%\.cloudflared\config.yml" (
  echo A named tunnel needs a one-time setup:
  echo   1. cloudflared tunnel login
  echo   2. cloudflared tunnel create cognimemory
  echo   3. cloudflared tunnel route dns cognimemory memory.yourdomain.com
  echo   4. Create %%USERPROFILE%%\.cloudflared\config.yml with:
  echo        tunnel: cognimemory
  echo        credentials-file: C:\Users\YOURNAME\.cloudflared\TUNNEL-ID.json
  echo        ingress:
  echo          - hostname: memory.yourdomain.com
  echo            service: http://localhost:3000
  echo          - service: http_status:404
  echo   Then run this file again and choose 2.
  pause
  exit /b 1
)
echo Starting the named tunnel from %USERPROFILE%\.cloudflared\config.yml
%CLOUDFLARED% tunnel run cognimemory
goto end

:end
echo.
echo Tunnel closed. Cognimemory itself is still running on this computer.
pause
