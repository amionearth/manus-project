param(
    [Parameter(Mandatory = $true)]
    [string]$OriginalProject
)
$ErrorActionPreference = "Stop"
$SourceRoot = (Resolve-Path -LiteralPath $OriginalProject).Path
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss_fff"
$BackupBase = Join-Path $SourceRoot "backups"
$BackupRoot = Join-Path $BackupBase ("face_identifier_" + $Stamp)
New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
$Copied = @()
foreach ($Name in @("main.py", "face_memory.db")) {
    $Source = Join-Path $SourceRoot $Name
    if (Test-Path -LiteralPath $Source -PathType Leaf) {
        Copy-Item -LiteralPath $Source -Destination (Join-Path $BackupRoot $Name)
        $Copied += $Name
    }
}
if ($Copied.Count -eq 0) {
    throw "Neither main.py nor face_memory.db was found under $SourceRoot. No source files were changed."
}
Write-Host "Backup folder: $BackupRoot"
Write-Host "Copied: $($Copied -join ', ')"
Write-Host "Source files were left unchanged."
