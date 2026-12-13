"""Stop Cognimemory's backend, web server, and supervised tunnel only."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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


def stop_tunnel_supervisors() -> int:
    root = str(Path(__file__).resolve().parents[1]).replace("'", "''")
    script = (
        "$root='" + root + "'; "
        "$p=Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'powershell.exe' "
        "-and $_.CommandLine -like '*tunnel-supervisor.ps1*' "
        "-and $_.CommandLine -like ('*'+$root+'*') } | ForEach-Object { [int]$_.ProcessId }; "
        "if ($p) { @($p) | ConvertTo-Json -Compress }"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, text=True, creationflags=0x08000000,
                             timeout=20).stdout.strip()
        if not out:
            return 0
        pids = json.loads(out)
        if isinstance(pids, int):
            pids = [pids]
        stopped = 0
        for pid in pids:
            result = subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                                    capture_output=True, creationflags=0x08000000, timeout=15)
            if result.returncode == 0:
                print(f"tunnel supervisor: stopped pid {pid} and its tunnel child")
                stopped += 1
        return stopped
    except Exception as exc:  # noqa: BLE001
        print(f"tunnel supervisor stop failed: {exc}")
        return 0


def main() -> int:
    stopped = stop_tunnel_supervisors()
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
