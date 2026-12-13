"""Download Liquid models with real progress reporting.

Run: python scripts/model_download.py brain embedding pii vision_small
Approval is explicit on the command line (listing the keys).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from comem.models.manager import get_manager  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("keys", nargs="+")
    args = ap.parse_args()
    manager = get_manager()
    for key in args.keys:
        manager.approve_download(key)
        print(f"downloading {key} ...", flush=True)
        started = time.time()
        last = [0.0]

        def progress(p: dict, key=key) -> None:
            now = time.time()
            if now - last[0] >= 5 or p.get("phase") == "done":
                last[0] = now
                print(f"  {key}: {p.get('phase')} {p.get('percent')}% "
                      f"{round((p.get('bytes') or 0) / 1024**2)} MB", flush=True)

        try:
            path = manager.download(key, progress)
            print(f"  done {key} -> {path} in {time.time() - started:.0f}s", flush=True)
        except Exception as exc:
            print(f"  FAILED {key}: {exc}", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
