$ErrorActionPreference = "Continue"
$root = "C:\Users\LENOVO\Desktop\project\manus\voice-system"
$py = "C:\Users\LENOVO\AppData\Local\Programs\Python\Python312\python.exe"
$venvPy = Join-Path $root ".venv\Scripts\python.exe"

Write-Host "=== [1/5] Creating venv ==="
if (-not (Test-Path $venvPy)) {
    & $py -m venv (Join-Path $root ".venv")
}
& $venvPy --version

Write-Host "=== [2/5] Upgrading pip ==="
& $venvPy -m pip install --upgrade pip setuptools wheel

Write-Host "=== [3/5] Installing CPU torch + torchaudio ==="
& $venvPy -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu

Write-Host "=== [4/5] Installing pyannote.audio, faster-whisper and helpers ==="
& $venvPy -m pip install "pyannote.audio>=4.0.0" faster-whisper soundfile pyyaml psutil scipy scikit-learn hf_xet python-dateutil

Write-Host "=== [5/5] Version report ==="
& $venvPy -c "import torch, torchaudio; print('torch', torch.__version__, 'cuda', torch.cuda.is_available()); import pyannote.audio; print('pyannote.audio', pyannote.audio.__version__); import faster_whisper; print('faster_whisper', faster_whisper.__version__); import ctranslate2; print('ctranslate2', ctranslate2.__version__)"

Write-Host "=== SETUP DONE (exit code $LASTEXITCODE) ==="
