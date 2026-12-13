"""Inspect what the diarization pipeline does stage by stage on a failing clip."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import torch  # noqa: E402

from voice_labeler.audio import load_audio  # noqa: E402
from voice_labeler.config import Config  # noqa: E402
from voice_labeler.models import ModelManager  # noqa: E402

cfg = Config.load()
pipe = ModelManager.get(cfg).pipeline()
print("instantiated:", pipe.instantiated)
print("current params:", {k: str(v)[:60] for k, v in (pipe.parameters() if callable(pipe.parameters) else {}).items()})

base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
for fname in ("turns_test.wav", "convo_ami_nik.wav"):
    audio, sr = load_audio(os.path.join(base, fname))
    d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
    print(f"\n=== {fname} ({len(audio)/sr:.1f}s)")
    seg = pipe.get_segmentations(d)
    if isinstance(seg, dict):
        for k, v in seg.items():
            n = len(list(v.itertracks(yield_label=True))) if hasattr(v, "itertracks") else "?"
            print(f"  segmentation[{k}]: {n} tracks")
    else:
        print("  segmentation:", type(seg).__name__, len(list(seg.itertracks(yield_label=True))))
    emb = pipe.get_embeddings(d, seg)
    print("  embeddings:", type(emb).__name__, getattr(emb, "shape", None))
    out = pipe(d)
    print("  final speakers:", sorted({l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}))
    print("  speaker_embeddings:", getattr(out, "speaker_embeddings", None) is not None)
