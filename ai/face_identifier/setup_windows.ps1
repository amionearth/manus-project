$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

function Invoke-Checked {
    param([string]$File, [string[]]$Arguments)
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE`: $File $($Arguments -join ' ')"
    }
}

if (Get-Command py -ErrorAction SilentlyContinue) {
    Invoke-Checked -File "py" -Arguments @("-3.12", "--version")
    Invoke-Checked -File "py" -Arguments @("-3.12", "-m", "venv", ".venv")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $version = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ($LASTEXITCODE -ne 0 -or $version.Trim() -ne "3.12") {
        throw "Install Python 3.12 x64 and make it available on PATH, or install the py launcher."
    }
    Invoke-Checked -File "python" -Arguments @("-m", "venv", ".venv")
} else {
    throw "Install Python 3.12 x64 and make it available on PATH."
}

$venvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
Invoke-Checked -File $venvPython -Arguments @("-m", "pip", "install", "--upgrade", "pip")
Invoke-Checked -File $venvPython -Arguments @("-m", "pip", "install", "-r", "requirements.txt")
Invoke-Checked -File $venvPython -Arguments @("-m", "pip", "install", "-e", ".[test]")
Invoke-Checked -File $venvPython -Arguments @("-m", "face_identifier.download_models", "--config", "config.yaml")
Invoke-Checked -File $venvPython -Arguments @("-m", "pytest")
Write-Host "Setup complete. Activate with: .\.venv\Scripts\Activate.ps1"
Write-Host "Try: python -m face_identifier.cli --help"
Write-Host "Open the webcam label window with: python -m face_identifier.cli camera"
