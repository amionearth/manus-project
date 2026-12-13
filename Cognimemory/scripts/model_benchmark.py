"""Run the real Liquid model benchmark and write JSON + Markdown reports.

Run: python scripts/model_benchmark.py [--image PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from comem.models.benchmark import Benchmark, summarize_markdown  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=str(ROOT / ".." / "face_identifier" / "captures"))
    ap.add_argument("--out", default="reports/model_benchmark")
    args = ap.parse_args()
    image = args.image
    p = Path(image)
    if p.is_dir():
        jpgs = sorted(p.glob("*.jpg")) + sorted(p.glob("*.png"))
        image = str(jpgs[-1]) if jpgs else None
    data = Benchmark().run(image_path=image)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    md = summarize_markdown(data)
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    print(md.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
