"""One-command verification for Cognimemory.

Runs the automated suites against an isolated data root (the tests do this
themselves) and prints a pass/fail table.  Add --with-models to also run the
real Liquid benchmark (about 10 minutes on this CPU-only laptop).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYTHON = os.environ.get("COGNIMEMORY_PYTHON") or sys.executable
SUITES = [
    ("core", "tests/test_core.py"),
    ("api", "tests/test_api.py"),
    ("desktop", "tests/test_desktop.py"),
    ("models", "tests/test_models.py"),
    ("setup", "tests/test_setup.py"),
]


def run_suite(name: str, path: str) -> tuple[str, str, float]:
    started = time.time()
    env = dict(os.environ)
    env["COGNIMEMORY_HOME"] = tempfile.mkdtemp(prefix=f"verify-{name}-")
    proc = subprocess.run([PYTHON, "-m", "pytest", path, "-q"], cwd=ROOT, env=env,
                          capture_output=True, text=True)
    tail = (proc.stdout or "").strip().splitlines()
    summary = tail[-1] if tail else (proc.stderr or "")[-200:]
    return ("PASS" if proc.returncode == 0 else "FAIL", summary,
            round(time.time() - started, 1))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-models", action="store_true",
                        help="also run the real Liquid model benchmark")
    args = parser.parse_args()
    rows = [run_suite(name, path) for name, path in SUITES]
    print(f"{'Suite':10} {'Result':6} {'Seconds':>8}  Summary")
    for (name, _), (result, summary, secs) in zip(SUITES, rows):
        print(f"{name:10} {result:6} {secs:8}  {summary}")
    failed = sum(1 for r, _, _ in rows if r == "FAIL")
    if args.with_models:
        started = time.time()
        proc = subprocess.run([PYTHON, "scripts/model_benchmark.py"], cwd=ROOT)
        print(f"{'models':10} {'PASS' if proc.returncode == 0 else 'FAIL':6} "
              f"{time.time() - started:8.0f}  reports/model_benchmark.md")
        failed += proc.returncode != 0
    print(f"\n{'ALL PASS' if failed == 0 else f'{failed} SUITE(S) FAILED'}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
