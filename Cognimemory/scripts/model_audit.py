"""Print the live Hugging Face availability/licence table for the Liquid stack.

Run: python scripts/model_audit.py [--json reports/model_audit.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from comem.models.registry import ModelRegistry  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="reports/model_audit.json")
    args = ap.parse_args()
    rows = ModelRegistry().audit()
    for r in rows:
        if r["available"]:
            mb = (r["total_bytes"] or 0) / 1024 ** 2
            print(f"{r['key']:16} {r['hf_id']:48} OK  licence={r['licence']} "
                  f"gated={r['gated']} size={mb:.0f} MB")
        else:
            print(f"{r['key']:16} {r['hf_id']:48} UNAVAILABLE  {r['error']}")
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
