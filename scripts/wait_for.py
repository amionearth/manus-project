"""Wait until a URL answers with HTTP < 500. Usage: wait_for.py URL [seconds]"""
from __future__ import annotations

import sys
import time
import urllib.request


def main() -> int:
    url = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 90.0
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status < 500:
                    print(f"ready after {int(timeout - (deadline - time.time()))}s: {url}")
                    return 0
                last = f"HTTP {resp.status}"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(1.5)
    print(f"timed out waiting for {url} ({last})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
