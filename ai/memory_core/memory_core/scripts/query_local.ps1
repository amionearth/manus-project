[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, ValueFromRemainingArguments = $true)]
    [string[]]$QueryArguments
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Python environment is missing. Run .\scripts\install_local_ai.ps1 first.'
}
& $Python (Join-Path $PSScriptRoot 'query_local.py') @QueryArguments
exit $LASTEXITCODE
