# Creates the "Cognimemory" desktop shortcut.
# The shortcut starts the hidden launcher, so no console/terminal window ever appears.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$wscript = Join-Path $env:SystemRoot "System32\wscript.exe"
$hidden = Join-Path $root "scripts\run_hidden.vbs"
$launch = Join-Path $root "scripts\launch.bat"
$desktop = [Environment]::GetFolderPath("Desktop")
$link = Join-Path $desktop "Cognimemory.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $wscript
$shortcut.Arguments = "`"$hidden`" `"$launch`""
$shortcut.WorkingDirectory = $root
$shortcut.Description = "Cognimemory - local memory companion"
$shortcut.WindowStyle = 7
$icon = Join-Path $root "scripts\cognimemory.ico"
if (Test-Path $icon) { $shortcut.IconLocation = "$icon,0" }
$shortcut.Save()

Write-Host "Shortcut created: $link"
