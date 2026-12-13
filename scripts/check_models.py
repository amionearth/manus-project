"""Report which AI models are available.

--status  exit 0 when every required model is installed, 1 otherwise
--verify  also re-check after a download and print a clear line per model
"""
from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "models" / "manifest.json"


def ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode())
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:  # noqa: BLE001
        return []


def main(argv: list[str]) -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    installed = ollama_models()
    ollama = shutil.which("ollama") is not None
    print(f"ollama cli       : {'found' if ollama else 'not installed'}")
    print(f"ollama server    : {'running' if installed else 'not running'}")
    missing = 0
    for entry in manifest["required"]:
        model = entry["model"]
        base = model.split(":")[0]
        ok = any(m == model or m.split(":")[0] == base for m in installed)
        state = "installed" if ok else "MISSING"
        print(f"{entry['key']:<16}: {model:<20} {state}")
        if not ok:
            missing += 1
            if "--verify" in argv:
                print(f"                  install with: {entry['download']}")
    for entry in manifest["bundled"]:
        path = ROOT / entry["path"]
        state = "present" if path.exists() else "MISSING"
        print(f"{entry['key']:<16}: {entry['label'][:20]:<20} {state}")
        if not path.exists():
            missing += 1
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
