"""Probe the real pyannote 4.2 API on a real clip before trusting the module."""
import os
import sys
import time

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from voice_labeler.audio import load_audio  # noqa: E402
from voice_labeler.config import Config  # noqa: E402
from voice_labeler.models import ModelManager  # noqa: E402

cfg = Config.load()
mm = ModelManager.get(cfg)
pipe = mm.pipeline()

print("pipeline.embedding type:", type(getattr(pipe, "embedding", None)).__name__)
emb_attr = getattr(pipe, "embedding", None)
for a in ("model", "window", "device", "min_num_samples"):
    if emb_attr is not None and hasattr(emb_attr, a):
        print(f"  embedding.{a}:", str(getattr(emb_attr, a))[:120])

wav_path = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio\convo_ami_nik.wav"
audio, sr = load_audio(wav_path)
print(f"audio: {len(audio)/sr:.2f}s @ {sr}Hz")

t0 = time.perf_counter()
out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
print(f"diarization: {time.perf_counter()-t0:.2f}s, output type {type(out).__name__}")
print("output attrs:", [a for a in dir(out) if not a.startswith("_")])
for name in ("speaker_diarization", "exclusive_speaker_diarization"):
    ann = getattr(out, name, None)
    if ann is None:
        print(f"{name}: MISSING")
        continue
    turns = [(round(s.start, 2), round(s.end, 2), str(l)) for s, _, l in ann.itertracks(yield_label=True)]
    print(f"{name}: {len(turns)} turns -> {turns[:6]}")
    try:
        print(f"  label_at(1.0) via annotation: {ann.label_at(1.0)}")
    except Exception as exc:  # noqa: BLE001
        print("  label_at not available:", exc)

# embedding API
inf = mm.embedding_inference()
from pyannote.core import Segment  # noqa: E402

file_dict = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
t0 = time.perf_counter()
res = inf.crop(file_dict, Segment(0.5, 3.5))
print(f"crop result type: {type(res).__name__}, took {time.perf_counter()-t0:.2f}s")
vec = res[0] if isinstance(res, tuple) else res
vec = np.asarray(vec)
print("embedding shape:", vec.shape, "dtype:", vec.dtype, "norm:", float(np.linalg.norm(vec)))

t0 = time.perf_counter()
whole = inf(file_dict)
wvec = whole[0] if isinstance(whole, tuple) else whole
print(f"whole-file embedding shape: {np.asarray(wvec).shape}, took {time.perf_counter()-t0:.2f}s")

# faster-whisper VAD API
from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402

segs = get_speech_timestamps(audio, VadOptions(threshold=0.5), sampling_rate=sr)
print(f"silero vad: {len(segs)} segments, first={segs[0] if segs else None}")
print("PROBE OK")
