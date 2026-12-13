#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT/.venv/bin/python"
else
  PYTHON_BIN="${MEMORY_CORE_PYTHON:-python3}"
fi
mkdir -p data logs

if [[ -n "${LLAMA_CPP_SERVER:-}" ]]; then
  LLAMA_SERVER="$LLAMA_CPP_SERVER"
elif [[ "$(uname -s)" == "Linux" && "$(uname -m)" == "aarch64" && -x "$ROOT/vendor/llama.cpp/build/bin/llama-server" ]]; then
  LLAMA_SERVER="$ROOT/vendor/llama.cpp/build/bin/llama-server"
  export LD_LIBRARY_PATH="$ROOT/vendor/llama.cpp/build/bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
elif command -v llama-server >/dev/null 2>&1; then
  LLAMA_SERVER="$(command -v llama-server)"
else
  echo "No compatible llama-server found. On Linux ARM64 use the bundled runtime; on another platform set LLAMA_CPP_SERVER to a compatible llama-server executable." >&2
  exit 1
fi

for model in \
  "$ROOT/models/lfm25/LFM2.5-1.2B-Instruct-Q4_K_M.gguf" \
  "$ROOT/models/embedding/LFM2.5-Embedding-350M-Q4_K_M.gguf"; do
  if [[ ! -s "$model" ]]; then
    echo "Missing model: $model. Run ./scripts/install_local_ai.sh first." >&2
    exit 1
  fi
done

for port in 8080 8081 8765; do
  if "$PYTHON_BIN" -c 'import socket,sys; s=socket.socket(); sys.exit(0 if s.connect_ex(("127.0.0.1",int(sys.argv[1]))) == 0 else 1)' "$port"; then
    echo "Port $port is already in use. Stop that service before starting memory_core." >&2
    exit 1
  fi
done

CHAT_PID=""
EMBED_PID=""
API_PID=""
cleanup() {
  local pid
  for pid in "$API_PID" "$EMBED_PID" "$CHAT_PID"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  for pid in "$API_PID" "$EMBED_PID" "$CHAT_PID"; do
    if [[ -n "$pid" ]]; then wait "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT INT TERM

"$LLAMA_SERVER" \
  -m "$ROOT/models/lfm25/LFM2.5-1.2B-Instruct-Q4_K_M.gguf" \
  -ngl 0 \
  --host 127.0.0.1 --port 8080 --ctx-size 2048 \
  --threads "${CHAT_THREADS:-4}" --threads-batch "${CHAT_THREADS:-4}" --parallel 1 \
  --alias LiquidAI/LFM2.5-1.2B-Instruct --no-webui \
  >"$ROOT/logs/llama-chat.log" 2>&1 &
CHAT_PID=$!

"$LLAMA_SERVER" \
  -m "$ROOT/models/embedding/LFM2.5-Embedding-350M-Q4_K_M.gguf" \
  -ngl 0 \
  --host 127.0.0.1 --port 8081 --ctx-size 512 \
  --threads "${EMBED_THREADS:-2}" --threads-batch "${EMBED_THREADS:-2}" --parallel 1 \
  --embeddings --alias LiquidAI/LFM2.5-Embedding-350M --no-webui \
  >"$ROOT/logs/llama-embedding.log" 2>&1 &
EMBED_PID=$!

wait_health() {
  local label="$1" port="$2" pid="$3" i
  for i in $(seq 1 180); do
    if "$PYTHON_BIN" - "$port" <<'PY' >/dev/null 2>&1
import sys
from urllib.request import urlopen
try:
    with urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=1):
        raise SystemExit(0)
except Exception:
    raise SystemExit(1)
PY
    then
      echo "$label is ready on 127.0.0.1:$port"
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "$label stopped during startup. See logs/ for details." >&2
      return 1
    fi
    sleep 1
  done
  echo "Timed out waiting for $label. See logs/ for details." >&2
  return 1
}

wait_health "Chat model" 8080 "$CHAT_PID"
wait_health "Embedding model" 8081 "$EMBED_PID"
"$PYTHON_BIN" "$ROOT/scripts/seed_demo.py" --config "$ROOT/config.yaml"

"$PYTHON_BIN" -m memory_core serve --config "$ROOT/config.yaml" >"$ROOT/logs/memory-core-api.log" 2>&1 &
API_PID=$!
wait_health "memory_core API" 8765 "$API_PID"

echo "Local API: http://127.0.0.1:8765"
echo "Try: python3 scripts/query_local.py 'Where are my house keys now?'"
echo "Press Ctrl+C to stop the API and both model servers."
wait "$API_PID"
