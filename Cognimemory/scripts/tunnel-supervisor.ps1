param([string]$Root = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = 'Continue'
$log = Join-Path $Root 'logs\tunnel.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
$mutex = [Threading.Mutex]::new($false, 'CognimemoryTunnelSupervisor')
if (-not $mutex.WaitOne(0)) { exit 0 }

function Read-EnvFile {
  $result = @{}
  $file = Join-Path $Root '.env'
  if (Test-Path $file) {
    foreach ($line in Get-Content $file) {
      if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$' -and $Matches[1] -notmatch '^#') {
        $result[$Matches[1]] = [Environment]::ExpandEnvironmentVariables($Matches[2].Trim('"'))
      }
    }
  }
  $result
}
function Write-Status($state, $mode, $url, $detail) {
  $data = @{ state=$state; mode=$mode; public_url=$url; detail=$detail; checked_at=(Get-Date).ToUniversalTime().ToString('o') }
  $settings = Read-EnvFile
  $dir = if ($settings['COMEM_DATA_DIR']) { [Environment]::ExpandEnvironmentVariables($settings['COMEM_DATA_DIR']) } else { Join-Path $env:LOCALAPPDATA 'Cognimemory\data' }
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $tmp = Join-Path $dir 'tunnel-status.tmp'
  [IO.File]::WriteAllText($tmp, ($data | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
  Move-Item -Force $tmp (Join-Path $dir 'tunnel-status.json')
}
$cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cloudflared) {
  foreach ($candidate in @("${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe", "$env:ProgramFiles\cloudflared\cloudflared.exe")) {
    if (Test-Path $candidate) { $cloudflared=$candidate; break }
  }
}
if (-not $cloudflared) { Write-Status 'offline' 'none' $null 'cloudflared is not installed.'; exit 1 }

while ($true) {
  $settings = Read-EnvFile
  $name = $settings['CLOUDFLARE_TUNNEL_NAME']
  $base = $settings['PUBLIC_BASE_URL']
  if ($base -and $base -notmatch '^https://[^/]+') { $base = $null }
  $mode = if ($name) { 'named' } else { 'quick' }
  $stdout = Join-Path $Root 'logs\cloudflared.out.log'
  $stderr = Join-Path $Root 'logs\cloudflared.err.log'
  Remove-Item $stdout,$stderr -Force -ErrorAction SilentlyContinue
  if ($name) {
    $args = @('tunnel','run',$name)
  } else {
    $args = @('tunnel','--no-autoupdate','--url','http://127.0.0.1:3000')
  }
  try {
    $proc = Start-Process -FilePath $cloudflared -ArgumentList $args -PassThru -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Add-Content $log "$(Get-Date -Format o) started $mode tunnel pid=$($proc.Id)"
    $public = $base
    $lastProbe = $null
    $lastProbeState = 'starting'
    while (-not $proc.HasExited) {
      Start-Sleep -Seconds 3
      $text = ''
      foreach ($f in @($stdout,$stderr)) { if (Test-Path $f) { $text += (Get-Content $f -Raw -ErrorAction SilentlyContinue) } }
      if (-not $base -and $text -match 'https://[a-z0-9-]+\.trycloudflare\.com') { $public = $Matches[0].TrimEnd('.') }
      if ($public) {
        if (-not $lastProbe -or ((Get-Date) - $lastProbe).TotalSeconds -ge 25) {
          $lastProbe = Get-Date
          try {
            $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 12 -Uri ($public.TrimEnd('/') + '/login')
            $lastProbeState = if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { 'connected' } else { 'degraded' }
          } catch { $lastProbeState='degraded' }
        }
        Write-Status $lastProbeState $mode $public $(if ($mode -eq 'quick') { 'Temporary Quick Tunnel URL; it can change after restart.' } else { 'Named tunnel.' })
      } else { Write-Status 'starting' $mode $null 'Waiting for Cloudflare to provide a public URL.' }
      if (-not (Test-NetConnection 127.0.0.1 -Port 3000 -InformationLevel Quiet)) {
        Write-Status 'local_offline' $mode $public 'Local Cognimemory is not reachable; tunnel will restart when the app is back.'
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        break
      }
    }
    if ($proc.HasExited) { Add-Content $log "$(Get-Date -Format o) tunnel exited code=$($proc.ExitCode)" }
  } catch { Add-Content $log "$(Get-Date -Format o) tunnel error: $_"; Write-Status 'offline' $mode $null "Tunnel error: $_" }
  Write-Status 'restarting' $mode $base 'Tunnel disconnected; retrying in 5 seconds.'
  Start-Sleep -Seconds 5
}
