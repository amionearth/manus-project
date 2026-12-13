"""Run the real evaluation on the ground-truth clips and report measured numbers.

The evaluation uses its own throw-away database (tests/eval.db), enrolls ami and
nik from their clips, then processes every test file in a fixed order:

    turns -> short -> stranger -> overlap -> noisy -> silence

Metrics per file and overall:
    * correct labels / evaluated utterances (accuracy)
    * how often a stranger was wrongly given a known name
    * realtime factor on CPU (wall clock / audio seconds)
    * peak RSS of the process while processing

Nothing here is invented: every number is printed from an actual run.
"""
from __future__ import annotations

import json
import statistics
import sys
import threading
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice_labeler.config import Config  # noqa: E402
from voice_labeler.pipeline import VoiceLabeler  # noqa: E402

AUDIO = ROOT / "tests" / "audio"
OUT = ROOT / "tests" / "outputs" / "eval"
ORDER = ["turns_test.wav", "short_test.wav", "stranger_test.wav",
         "overlap_test.wav", "noisy_test.wav", "silence_test.wav"]


class RamSampler:
    def __init__(self):
        self.peak = 0
        self._stop = threading.Event()
        self._proc = psutil.Process()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                rss = self._proc.memory_info().rss
                for child in self._proc.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except psutil.Error:
                        pass
                self.peak = max(self.peak, rss)
            except psutil.Error:
                pass
            self._stop.wait(0.1)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=2)


def overlap_share(utt: dict, gt: list[dict]) -> tuple[str | None, float]:
    """Dominant ground-truth speaker for an utterance and its time share."""
    span = max(1e-6, utt["end"] - utt["start"])
    best, best_overlap = None, 0.0
    for g in gt:
        ov = min(utt["end"], g["end"]) - max(utt["start"], g["start"])
        if ov > best_overlap:
            best, best_overlap = g["speaker"], ov
    return best, best_overlap / span


def evaluate_file(result: dict, gt: list[dict]) -> dict:
    by_key = {s["speaker_key"]: s for s in result["speakers"]}
    evaluated = correct = uncertain = stranger_total = stranger_named = 0
    skipped = 0
    rows = []
    for utt in result["utterances"]:
        expected, share = overlap_share(utt, gt)
        speaker = by_key.get(utt["speaker_key"], {})
        predicted_name = speaker.get("name") or None
        status = speaker.get("status")
        if expected is None or share < 0.5:
            skipped += 1
            continue
        evaluated += 1
        if status == "uncertain":
            uncertain += 1
        ok = False
        if expected == "stranger":
            stranger_total += 1
            ok = status != "identified"          # unknown or uncertain is fine
            if status == "identified":
                stranger_named += 1
        else:
            ok = status == "identified" and predicted_name == expected
        correct += int(ok)
        rows.append(
            {
                "start": utt["start"], "end": utt["end"], "text": utt["text"],
                "expected": expected, "predicted": utt["display_label"],
                "status": status, "score": speaker.get("match_score"), "ok": ok,
                "overlap": utt["overlap"],
            }
        )
    accuracy = correct / evaluated if evaluated else None
    return {
        "evaluated_utterances": evaluated,
        "correct": correct,
        "accuracy": accuracy,
        "uncertain": uncertain,
        "stranger_utterances": stranger_total,
        "stranger_wrongly_named": stranger_named,
        "skipped_boundary_utterances": skipped,
        "rows": rows,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    db = ROOT / "tests" / "eval.db"
    if db.exists():
        db.unlink()

    base = Config.load()
    base.set("storage.db_path", str(db))
    base.set("storage.output_dir", str(OUT))
    base.set("logging.file", str(ROOT / "tests" / "eval.log"))
    cfg_path = ROOT / "tests" / "eval_config.yaml"
    base.save(cfg_path)

    lab = VoiceLabeler(cfg_path)
    print("preloading models ...")
    load_times = lab.preload()
    print("model load times:", load_times)

    enroll = {}
    for name, relation, clip in [
        ("ami", "self", AUDIO / "enroll_ami.wav"),
        ("nik", "friend of ami", AUDIO / "enroll_nik.wav"),
    ]:
        enroll[name] = lab.enroll(name, relation, clip)
        print(f"enrolled {name}: {enroll[name]['person_id']}")

    gt_all = json.loads((AUDIO / "ground_truth.json").read_text(encoding="utf-8"))
    report: dict = {"enroll": enroll, "files": {}, "totals": {}}
    tot_eval = tot_correct = tot_stranger = tot_named = 0
    rtfs, rams = [], []

    for fname in ORDER:
        path = AUDIO / fname
        print(f"\n=== {fname} ===")
        with RamSampler() as ram:
            t0 = time.perf_counter()
            result = lab.process_audio(path, output_path=OUT / f"{path.stem}.json")
            wall = time.perf_counter() - t0
        metrics = evaluate_file(result, gt_all.get(fname, []))
        duration = result["source"]["duration_s"]
        metrics.update(
            {
                "duration_s": duration,
                "wall_s": round(wall, 2),
                "realtime_factor": round(wall / duration, 2) if duration else 0.0,
                "stage_rtf": result["timings"]["realtime_factor"],
                "peak_ram_mb": round(ram.peak / 1e6, 1),
                "speakers": [
                    {k: s[k] for k in ("speaker_key", "display_label", "status", "match_score", "total_speech_s")}
                    for s in result["speakers"]
                ],
                "n_utterances": len(result["utterances"]),
                "n_overlap_flagged": sum(1 for u in result["utterances"] if u["overlap"]),
                "errors": result["errors"],
            }
        )
        report["files"][fname] = metrics
        rtfs.append(metrics["realtime_factor"])
        rams.append(metrics["peak_ram_mb"])
        tot_eval += metrics["evaluated_utterances"]
        tot_correct += metrics["correct"]
        tot_stranger += metrics["stranger_utterances"]
        tot_named += metrics["stranger_wrongly_named"]
        print(
            f"  utterances={metrics['n_utterances']} evaluated={metrics['evaluated_utterances']} "
            f"correct={metrics['correct']} accuracy={metrics['accuracy']} "
            f"RTF={metrics['realtime_factor']} peakRAM={metrics['peak_ram_mb']}MB "
            f"overlap_flagged={metrics['n_overlap_flagged']}"
        )
        for s in metrics["speakers"]:
            print(f"    {s['speaker_key']}: {s['display_label']} [{s['status']}] {s['match_score']} ({s['total_speech_s']}s)")

    report["totals"] = {
        "evaluated_utterances": tot_eval,
        "correct": tot_correct,
        "accuracy": (tot_correct / tot_eval) if tot_eval else None,
        "stranger_utterances": tot_stranger,
        "stranger_wrongly_named": tot_named,
        "mean_realtime_factor": round(statistics.mean(rtfs), 2) if rtfs else None,
        "max_peak_ram_mb": max(rams) if rams else None,
        "model_load_s": {k: round(v, 1) for k, v in load_times.items()},
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== TOTALS ===")
    print(json.dumps(report["totals"], indent=2))
    print(f"\nfull report: {OUT / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
