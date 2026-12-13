"""Stop the Cognimemory backend (8770) and web server (3000) without touching other programs."""
from __future__ import annotations

import json
import subprocess
import sys

PORTS = (8770, 8771, 3000)


def listeners(port: int) -> list[int]:
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                             creationflags=0x08000000, timeout=15).stdout
    except Exception:  # noqa: BLE001
        return []
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
            try:
                pids.add(int(parts[4]))
            except ValueError:
                pass
    return sorted(pids)


def command_line(pid: int) -> str:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
            capture_output=True, text=True, creationflags=0x08000000, timeout=20).stdout
        return out.strip()
    except Exception:  # noqa: BLE001
        return ""


def main() -> int:
    stopped = 0
    for port in PORTS:
        for pid in listeners(port):
            cmd = command_line(pid)
            ours = any(token in cmd for token in ("comem", "next", "node", "cloudflared"))
            if not ours:
                print(f"port {port}: pid {pid} is not Cognimemory ({cmd[:60]}), leaving it alone")
                continue
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=0x08000000)
            print(f"port {port}: stopped pid {pid}")
            stopped += 1
    print(json.dumps({"stopped": stopped}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
