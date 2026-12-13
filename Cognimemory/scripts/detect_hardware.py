"""Detect CPU, memory, disk and available AI runtimes. Informational only."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import urllib.request


def cpu_name() -> str:
    try:
        out = subprocess.run(["wmic", "cpu", "get", "name"], capture_output=True, text=True,
                             creationflags=0x08000000, timeout=15).stdout.splitlines()
        names = [line.strip() for line in out if line.strip() and "Name" not in line]
        return names[0] if names else platform.processor()
    except Exception:  # noqa: BLE001
        return platform.processor() or "unknown"


def main() -> int:
    try:
        import psutil

        cores = psutil.cpu_count(logical=True)
        ram = psutil.virtual_memory().total / (1024 ** 3)
    except Exception:  # noqa: BLE001
        cores, ram = os.cpu_count(), 0.0

    free_gb = shutil.disk_usage(os.environ.get("LOCALAPPDATA", ".")).free / (1024 ** 3)
    print(f"cpu              : {cpu_name()} ({cores} threads)")
    print(f"memory           : {ram:.1f} GB")
    print(f"free disk        : {free_gb:.0f} GB")

    runtimes = []
    if shutil.which("ollama"):
        runtimes.append("ollama")
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as resp:
            if resp.status == 200:
                runtimes.append("ollama-server")
    except Exception:  # noqa: BLE001
        pass
    print(f"ai runtimes      : {', '.join(runtimes) if runtimes else 'none (Ollama not installed)'}")

    profile = "light"
    if ram >= 16 and cores and cores >= 6:
        profile = "balanced"
    if ram >= 32:
        profile = "high"
    print(f"suggested profile: {profile}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
