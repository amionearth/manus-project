#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

usage() {
  cat <<'EOF'
Install memory_core's local AI on Linux ARM64:
  ./scripts/install_local_ai.sh

This creates .venv, installs Python packages from the bundled wheelhouse,
checks the test suite, and downloads the chat and embedding GGUF files from
Liquid AI's official Hugging Face repositories. The model downloads total
about 960 MB and require an internet connection once. Inference is local.

Environment:
  PYTHON_BIN  Python 3.12 executable (default: python3.12)
  HF_TOKEN    Optional Hugging Face token, only needed if upstream access requires it
EOF
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi
if [[ "$#" -ne 0 ]]; then
  usage >&2
  exit 2
fi

for command_name in curl sha256sum awk; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "Required command '$command_name' is missing. Install it and rerun this script." >&2
    exit 1
  fi
done

PYTHON_BIN="${PYTHON_BIN:-python3.12}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3.12 is required. Install it or set PYTHON_BIN to a Python 3.12 executable." >&2
  exit 1
fi

if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "aarch64" ]]; then
  if [[ -z "${LLAMA_CPP_SERVER:-}" ]] && ! command -v llama-server >/dev/null 2>&1; then
    echo "This ZIP's bundled llama.cpp runtime is Linux ARM64 only. Install a compatible llama-server and put it on PATH or set LLAMA_CPP_SERVER before setup." >&2
    exit 1
  fi
fi

if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi
PYTHON="$ROOT/.venv/bin/python"
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)'; then
  echo "The existing .venv is not Python 3.12. Remove .venv and rerun this script with Python 3.12." >&2
  exit 1
fi

if [[ "$(uname -s)" == "Linux" && "$(uname -m)" == "aarch64" ]]; then
  echo "Installing Python dependencies from the bundled offline wheelhouse..."
  "$PYTHON" -m pip install --no-index --find-links "$ROOT/runtime/python-wheelhouse" -r "$ROOT/requirements.txt"
else
  echo "Installing Python dependencies from PyPI for this non-bundled platform..."
  "$PYTHON" -m pip install -r "$ROOT/requirements.txt"
fi

echo "Running memory_core tests..."
"$PYTHON" -m pytest -q

download_model() {
  local relative_path="$1"
  local url="$2"
  local destination="$ROOT/$relative_path"
  local partial="$destination.part"
  local expected_sha256
  local actual_sha256
  local -a curl_args=(--show-error --fail --location --retry 5 --retry-delay 2 --connect-timeout 30 --continue-at - --output "$partial")

  expected_sha256="$(awk -v target="$relative_path" '$1 !~ /^#/ && $2 == target {print $1}' "$ROOT/models/DOWNLOAD_SHA256SUMS")"
  if [[ ! "$expected_sha256" =~ ^[[:xdigit:]]{64}$ ]]; then
    echo "No valid SHA-256 entry for $relative_path in models/DOWNLOAD_SHA256SUMS." >&2
    exit 1
  fi

  mkdir -p "$(dirname "$destination")"
  if [[ -f "$destination" ]]; then
    actual_sha256="$(sha256sum "$destination" | awk '{print $1}')"
    if [[ "$actual_sha256" == "$expected_sha256" ]]; then
      echo "Already installed and verified: $relative_path"
      return 0
    fi
    echo "Existing model failed SHA-256 verification: $relative_path" >&2
    echo "Move or delete it, then rerun this installer." >&2
    exit 1
  fi

  if [[ -n "${HF_TOKEN:-}" ]]; then
    curl_args+=(--header "Authorization: Bearer $HF_TOKEN")
  fi

  echo "Downloading $relative_path (large file; this may take a while)..."
  curl "${curl_args[@]}" "$url"
  actual_sha256="$(sha256sum "$partial" | awk '{print $1}')"
  if [[ "$actual_sha256" != "$expected_sha256" ]]; then
    echo "SHA-256 mismatch for $relative_path; the partial download is being removed." >&2
    rm -f "$partial"
    exit 1
  fi
  mv "$partial" "$destination"
  echo "Installed and verified: $relative_path"
}

download_model \
  "models/lfm25/LFM2.5-1.2B-Instruct-Q4_K_M.gguf" \
  "https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/resolve/main/LFM2.5-1.2B-Instruct-Q4_K_M.gguf?download=true"

download_model \
  "models/embedding/LFM2.5-Embedding-350M-Q4_K_M.gguf" \
  "https://huggingface.co/LiquidAI/LFM2.5-Embedding-350M-GGUF/resolve/main/LFM2.5-Embedding-350M-Q4_K_M.gguf?download=true"

sha256sum -c "$ROOT/models/DOWNLOAD_SHA256SUMS"
echo "Local AI installation is complete. Start it with: ./scripts/run_local.sh"
