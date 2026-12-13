"""Process one clip with the evaluation database: python scripts/quick_process.py FILE"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice_labeler.pipeline import VoiceLabeler  # noqa: E402

lab = VoiceLabeler(ROOT / "tests" / "eval_config.yaml")
for arg in sys.argv[1:]:
    path = Path(arg) if Path(arg).is_absolute() else ROOT / "tests" / "audio" / arg
    result = lab.process_audio(path, output_path=ROOT / "tests" / "outputs" / "eval" / f"{path.stem}.json")
    print(f"== {path.name}")
    for s in result["speakers"]:
        print(f"   {s['speaker_key']}: {s['display_label']} [{s['status']}] {s['match_score']} speech={s['total_speech_s']}s")
    for u in result["utterances"]:
        flag = " OVERLAP" if u["overlap"] else ""
        print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['display_label']:<24}{flag} | {u['text'][:60]}")
    print("   timings:", json.dumps(result["timings"]))
