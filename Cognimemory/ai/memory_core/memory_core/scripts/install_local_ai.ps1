[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $Root
$RuntimeArchive = Join-Path $Root 'vendor\llama.cpp\llama-b12977-bin-win-cpu-x64.zip'
$RuntimeDirectory = Join-Path $Root 'vendor\llama.cpp\windows-cpu-x64'
$RuntimeChecksumFile = Join-Path $Root 'CHECKSUMS.sha256'
$ModelChecksumFile = Join-Path $Root 'models\DOWNLOAD_SHA256SUMS'
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'

function Get-ExpectedHash([string]$ManifestPath, [string]$RelativePath) {
    foreach ($line in [System.IO.File]::ReadLines($ManifestPath)) {
        if ($line -match '^\s*([0-9a-fA-F]{64})\s+(.+?)\s*$') {
            $hash = $Matches[1]
            $path = $Matches[2]
            if ($path -ceq $RelativePath) { return $hash.ToUpperInvariant() }
        }
    }
    throw "No SHA-256 entry for '$RelativePath' in $ManifestPath."
}

function Assert-LastExitCode([string]$Action) {
    if ($LASTEXITCODE -ne 0) { throw "$Action failed with exit code $LASTEXITCODE." }
}

$Curl = Get-Command 'curl.exe' -ErrorAction SilentlyContinue
if (-not $Curl) { throw 'curl.exe is required. Windows 10/11 includes it; otherwise install curl and add it to PATH.' }
$PythonLauncher = Get-Command 'py.exe' -ErrorAction SilentlyContinue
if (-not $PythonLauncher) { throw 'Python 3.12 with the py.exe launcher is required. Install it using: winget install --exact --id Python.Python.3.12' }
$PyPath = $PythonLauncher.Source
& $PyPath -3.12 --version
Assert-LastExitCode 'Checking Python 3.12'

if (-not (Test-Path -LiteralPath $VenvPython)) {
    & $PyPath -3.12 -m venv (Join-Path $Root '.venv')
    Assert-LastExitCode 'Creating the Python virtual environment'
}
$venvVersion = (& $VenvPython --version 2>&1 | Out-String).Trim()
if ($venvVersion -notmatch '^Python 3\.12\.') {
    throw "The existing .venv is not Python 3.12 ($venvVersion). Remove .venv and rerun this script."
}

Write-Host 'Installing Python dependencies from PyPI...'
& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $Root 'requirements.txt')
Assert-LastExitCode 'Installing Python dependencies'

Write-Host 'Running the memory_core test suite...'
& $VenvPython -m pytest -q
Assert-LastExitCode 'Running memory_core tests'

$runtimeHash = Get-ExpectedHash $RuntimeChecksumFile 'vendor/llama.cpp/llama-b12977-bin-win-cpu-x64.zip'
$actualRuntimeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $RuntimeArchive).Hash
if ($actualRuntimeHash -ine $runtimeHash) {
    throw 'The bundled Windows llama.cpp runtime ZIP failed SHA-256 verification.'
}

$server = Get-ChildItem -LiteralPath $RuntimeDirectory -Filter 'llama-server.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $server) {
    if (Test-Path -LiteralPath $RuntimeDirectory) { Remove-Item -LiteralPath $RuntimeDirectory -Recurse -Force }
    New-Item -ItemType Directory -Path $RuntimeDirectory -Force | Out-Null
    Write-Host 'Extracting the bundled llama.cpp Windows CPU runtime...'
    Expand-Archive -LiteralPath $RuntimeArchive -DestinationPath $RuntimeDirectory -Force
    Get-ChildItem -LiteralPath $RuntimeDirectory -File -Recurse | Unblock-File -ErrorAction SilentlyContinue
    $server = Get-ChildItem -LiteralPath $RuntimeDirectory -Filter 'llama-server.exe' -File -Recurse | Select-Object -First 1
}
if (-not $server) { throw 'llama-server.exe was not found in the extracted Windows runtime.' }
& $server.FullName --version
Assert-LastExitCode 'Starting the bundled llama-server runtime'

function Install-Model([string]$RelativePath, [string]$Url) {
    $expectedHash = Get-ExpectedHash $ModelChecksumFile $RelativePath
    $destination = Join-Path $Root ($RelativePath -replace '/', '\')
    $partial = "$destination.part"
    $directory = Split-Path -Parent $destination
    New-Item -ItemType Directory -Path $directory -Force | Out-Null

    if (Test-Path -LiteralPath $destination -PathType Leaf) {
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash
        if ($actual -ieq $expectedHash) {
            Write-Host "Already installed and verified: $RelativePath"
            return
        }
        throw "Existing model failed SHA-256 verification: $RelativePath. Move or delete it before retrying."
    }

    $curlArgs = @('--fail', '--location', '--retry', '5', '--retry-delay', '2', '--connect-timeout', '30', '--continue-at', '-', '--output', $partial)
    if ($env:HF_TOKEN) { $curlArgs += @('--header', "Authorization: Bearer $env:HF_TOKEN") }
    $curlArgs += $Url
    Write-Host "Downloading $RelativePath. The two required models total about 960 MB."
    & $Curl.Source @curlArgs
    Assert-LastExitCode "Downloading $RelativePath"

    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $partial).Hash
    if ($actual -ine $expectedHash) {
        Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
        throw "SHA-256 mismatch for $RelativePath; the partial download was removed."
    }
    Move-Item -LiteralPath $partial -Destination $destination -Force
    Write-Host "Installed and verified: $RelativePath"
}

Install-Model 'models/lfm25/LFM2.5-1.2B-Instruct-Q4_K_M.gguf' 'https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/resolve/main/LFM2.5-1.2B-Instruct-Q4_K_M.gguf?download=true'
Install-Model 'models/embedding/LFM2.5-Embedding-350M-Q4_K_M.gguf' 'https://huggingface.co/LiquidAI/LFM2.5-Embedding-350M-GGUF/resolve/main/LFM2.5-Embedding-350M-Q4_K_M.gguf?download=true'

Write-Host 'Windows local AI installation is complete.'
Write-Host 'Start services with: powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_local.ps1'
