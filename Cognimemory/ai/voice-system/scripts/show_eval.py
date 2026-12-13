"""Print evaluation rows: python scripts/show_eval.py [file ...]"""
import json
import sys
from pathlib import Path

report = json.load(open(Path(__file__).parent.parent / "tests" / "outputs" / "eval" / "report.json", encoding="utf-8"))
files = sys.argv[1:] or list(report["files"])
for name in files:
    f = report["files"][name]
    print(f"== {name}  accuracy={f['accuracy']} stranger={f['stranger_utterances']} wrongly_named={f['stranger_wrongly_named']}")
    for r in f["rows"]:
        mark = "OK " if r["ok"] else "BAD"
        print(f"   {mark} {r['start']:6.2f}-{r['end']:6.2f} exp={r['expected']:<9} pred={r['predicted']:<22} "
              f"status={r['status']:<10} score={r['score']} | {r['text'][:50]}")
