# Opens http://localhost:3000 in an app-style Edge or Chrome window, or the default browser.
$url = "http://localhost:3000"
$local = [Environment]::GetEnvironmentVariable("LOCALAPPDATA")
if (-not $local) { $local = "$env:USERPROFILE\AppData\Local" }

$candidates = @(
  "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
  "C:\Program Files\Microsoft\Edge\Application\msedge.exe",
  "C:\Program Files\Google\Chrome\Application\chrome.exe",
  "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
  "$local\Google\Chrome\Application\chrome.exe"
)

foreach ($key in @(
  "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
  "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
)) {
  try {
    $p = (Get-ItemProperty -Path $key -ErrorAction Stop).'(default)'
    if ($p) { $candidates += $p.Trim('"') }
  } catch { }
}

$browser = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
$profile = "$local\Cognimemory\browser-profile"
if ($browser) {
  Start-Process -FilePath $browser -ArgumentList @(
    "--app=$url", "--window-size=1280,860", "--user-data-dir=$profile", "--no-first-run",
    "--no-default-browser-check"
  )
  Write-Host "Opened the app window with $browser"
} else {
  Start-Process $url
  Write-Host "Edge/Chrome not found - opened the default browser instead."
}
