"""Are the two voices separable at all on turns_test, and what happens with num_speakers=2?"""
import json
import os
import sys

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pyannote.core import Segment  # noqa: E402

from voice_labeler.audio import load_audio  # noqa: E402
from voice_labeler.config import Config  # noqa: E402
from voice_labeler.db import normalize  # noqa: E402
from voice_labeler.models import ModelManager  # noqa: E402

cfg = Config.load()
mm = ModelManager.get(cfg)
inf = mm.embedding_inference()
pipe = mm.pipeline()
base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"

audio, sr = load_audio(os.path.join(base, "turns_test.wav"))
d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
gt = json.load(open(os.path.join(base, "ground_truth.json"), encoding="utf-8"))["turns_test.wav"]

vecs = []
for g in gt:
    v = normalize(np.asarray(inf.crop(d, Segment(g["start"], g["end"]))))
    vecs.append(v)
    print(f"{g['speaker']:>5} {g['start']:5.2f}-{g['end']:5.2f} ({g['end']-g['start']:.1f}s)")

print("\nper-turn cosine matrix")
print("      " + " ".join(f"{i:5d}" for i in range(len(vecs))))
for i, a in enumerate(vecs):
    print(f"{i:2d} {gt[i]['speaker'][:3]:>3} " + " ".join(f"{float(np.dot(a, b)):5.2f}" for b in vecs))

same = [float(np.dot(vecs[i], vecs[j])) for i in range(len(vecs)) for j in range(i + 1, len(vecs)) if gt[i]["speaker"] == gt[j]["speaker"]]
diff = [float(np.dot(vecs[i], vecs[j])) for i in range(len(vecs)) for j in range(i + 1, len(vecs)) if gt[i]["speaker"] != gt[j]["speaker"]]
print(f"\nsame-speaker turns: mean={np.mean(same):.3f} max={np.max(same):.3f}")
print(f"different-speaker turns: mean={np.mean(diff):.3f} max={np.max(diff):.3f}")

for kwargs in ({}, {"num_speakers": 2}, {"min_speakers": 2, "max_speakers": 3}):
    out = pipe(d, **kwargs)
    turns = [(round(s.start, 1), round(s.end, 1), l) for s, _, l in out.speaker_diarization.itertracks(yield_label=True)]
    print(f"\npipeline{kwargs or ' (auto)'}: {len({t[2] for t in turns})} speakers, {len(turns)} turns -> {turns[:8]}")
