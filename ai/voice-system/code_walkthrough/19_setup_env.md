# `scripts/setup_env.ps1` (18 lines)

**Purpose:** creates the virtual environment and installs everything, then prints a version report. This is the script that actually built this laptop's `.venv` (its output is in `scripts/setup.log`, 368 lines).

**Who calls it:** a human, once, from PowerShell. It is **not** used by the module or the tests.

```
1  $ErrorActionPreference = "Continue"
2  $root = "C:\Users\LENOVO\Desktop\project\manus\voice-system"
3  $py = "C:\Users\LENOVO\AppData\Local\Programs\Python\Python312\python.exe"
4  $venvPy = Join-Path $root ".venv\Scripts\python.exe"
```

- Line 1: **`Continue`, not `Stop`** — a failing pip command does not abort the script, so you see every error at once. The trade-off is that the script can "succeed" overall while an install failed; read the log.
- Lines 2–3: **hard-coded paths of this laptop** (fragile, must be edited on any other machine).
- Line 4: the venv interpreter.

```
6  Write-Host "=== [1/5] Creating venv ==="
7  if (-not (Test-Path $venvPy)) {
8      & $py -m venv (Join-Path $root ".venv")
9  }
10 & $venvPy --version
```

Line 7 makes it **idempotent**: an existing venv is reused rather than rebuilt, which matters because rebuilding would throw away 5 GB of torch.

```
12 Write-Host "=== [2/5] Upgrading pip ==="
13 & $venvPy -m pip install --upgrade pip setuptools wheel
```

A current pip is needed because older versions cannot resolve the newer wheel tags for torch/numpy on Python 3.12.

```
15 Write-Host "=== [3/5] Installing CPU torch + torchaudio ==="
16 & $venvPy -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
```

**The most important line in the file.** Without `--index-url .../cpu`, pip installs the CUDA build: about 2.5 GB of GPU libraries that are useless here and that can fail on a machine without the CUDA runtime. Note that this line is **not pinned** — it installs whatever is current (here 2.15.0+cpu), whereas `requirements.txt` pins exact versions.

```
18 Write-Host "=== [4/5] Installing pyannote.audio, faster-whisper and helpers ==="
19 & $venvPy -m pip install "pyannote.audio>=4.0.0" faster-whisper soundfile pyyaml psutil scipy scikit-learn hf_xet python-dateutil
```

Also **not pinned** (`>=4.0.0`), which is why the actual versions are recorded in `requirements.txt` and in the `download_report.json` produced by `download_models.py`. `scikit-learn` and `python-dateutil` are pulled in as convenience extras — pyannote and faster-whisper need them indirectly, so installing them explicitly avoids a resolver surprise. `hf_xet` enables the fast Xet download backend for Hugging Face.

```
21 Write-Host "=== [5/5] Version report ==="
22 & $venvPy -c "import torch, torchaudio; print('torch', torch.__version__, 'cuda', torch.cuda.is_available()); import pyannote.audio; print('pyannote.audio', pyannote.audio.__version__); import faster_whisper; print('faster_whisper', faster_whisper.__version__); import ctranslate2; print('ctranslate2', ctranslate2.__version__)"
24 Write-Host "=== SETUP DONE (exit code $LASTEXITCODE) ==="
```

Line 22 prints the four versions that matter for compatibility, plus `cuda` — on this machine `False`, which is the proof that everything runs on the CPU. Line 24 prints the exit code of the **last** command only.

**Not done by this script:** installing ffmpeg, accepting the model licence, setting `HF_TOKEN`, or downloading the models (that is `download_models.py`). Those are the four manual steps in MODULE_DOCS section 5.1–5.3.
