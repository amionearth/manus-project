"""Print one transcript JSON compactly: python scripts/show_output.py file.json"""
import json
import sys

for path in sys.argv[1:]:
    data = json.load(open(path, encoding="utf-8"))
    print(f"== {path}")
    for s in data["speakers"]:
        print(f"   speaker {s['speaker_key']}: {s['display_label']} [{s['status']}] "
              f"score={s['match_score']} speech={s['total_speech_s']}s")
    for u in data["utterances"]:
        flag = " OVERLAP" if u["overlap"] else ""
        print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['speaker_key']:>10} "
              f"{u['display_label']:<24}{flag} | {u['text'][:70]}")
