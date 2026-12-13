"""End-to-end CLI smoke test: enroll already done in voice_labeler.db.

Checks rename -> old transcript shows new name -> delete, plus background
processing and cooperative cancellation. Prints PASS/FAIL per step.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
AUDIO = ROOT / "tests" / "audio"
OUT = ROOT / "tests" / "outputs" / "smoke"
OUT.mkdir(parents=True, exist_ok=True)
results: list[tuple[str, bool, str]] = []


def run(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, "-m", "voice_labeler", *args],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def main() -> int:
    # 1. list + calibrate
    p = run("list-people")
    check("list-people", p.returncode == 0 and "p_ami" in p.stdout, p.stdout.strip()[:120])
    p = run("calibrate")
    check("calibrate", p.returncode == 0 and "same_speaker" in p.stdout, p.stdout.strip()[:160])

    # 2. process a clip with a stranger
    transcript = OUT / "smoke_stranger.json"
    p = run("process", str(AUDIO / "stranger_test.wav"), "--out", str(transcript))
    ok = p.returncode == 0 and transcript.exists()
    data = json.loads(transcript.read_text(encoding="utf-8")) if ok else {}
    unknown = [s for s in data.get("speakers", []) if s["status"] == "unknown" and s["name"]]
    check("process stranger -> unknown voice", ok and bool(unknown), str([s["display_label"] for s in unknown]))

    if unknown:
        pid = unknown[0]["person_id"]
        # 3. rename it
        p = run("rename", pid, "--name", "sarah", "--relation", "daughter of ami")
        check("rename", p.returncode == 0 and "sarah (daughter of ami)" in p.stdout, p.stdout.strip()[:120])

        # 4. the old transcript must now show the new name
        p = run("render", str(transcript))
        relabelled = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip().startswith("{") else {}
        labels = {u["display_label"] for u in relabelled.get("utterances", [])}
        check("render old transcript with new name", "sarah (daughter of ami)" in labels, str(sorted(labels)))

        # 5. delete
        p = run("delete", pid, "--yes")
        check("delete person", p.returncode == 0 and '"deleted": true' in p.stdout, p.stdout.strip()[:120])
        p = run("list-people")
        check("deleted person is gone", "sarah" not in p.stdout)

    # 6. background processing
    bg_json = OUT / "smoke_bg.json"
    cancel_flag = OUT / "never.flag"
    p = run("process", str(AUDIO / "turns_test.wav"), "--out", str(bg_json),
            "--background", "--cancel-file", str(cancel_flag))
    started = p.returncode == 0 and "started in background" in p.stdout
    deadline = time.time() + 300
    while time.time() < deadline and not bg_json.exists():
        time.sleep(2)
    check("background process writes JSON", started and bg_json.exists(), bg_json.name)

    # 7. cancellation
    flag = OUT / "stop.flag"
    flag.write_text("stop", encoding="utf-8")
    t0 = time.time()
    p = run("process", str(AUDIO / "turns_test.wav"), "--cancel-file", str(flag),
            "--out", str(OUT / "cancelled.json"))
    flag.unlink(missing_ok=True)
    check(
        "cancel before first stage",
        p.returncode == 130 and "cancelled" in (p.stdout + p.stderr),
        f"exit={p.returncode} in {time.time() - t0:.1f}s",
    )
    check("cancelled run wrote no JSON", not (OUT / "cancelled.json").exists())

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
