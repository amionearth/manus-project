"""Sweep the VBx clustering threshold and count detected speakers per clip."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import torch  # noqa: E402

from voice_labeler.audio import load_audio  # noqa: E402
from voice_labeler.config import Config  # noqa: E402
from voice_labeler.models import ModelManager  # noqa: E402

cfg = Config.load()
pipe = ModelManager.get(cfg).pipeline()
base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
clips = {"turns": "turns_test.wav", "convo": "convo_ami_nik.wav", "stranger": "stranger_test.wav"}
thresholds = [0.6, 0.7, 0.8, 0.9, 1.0]

for t in thresholds:
    pipe.instantiate({"clustering": {"threshold": t}})
    row = []
    for name, fname in clips.items():
        audio, sr = load_audio(os.path.join(base, fname))
        out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
        labels = {l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}
        row.append(f"{name}={len(labels)}")
    print(f"threshold {t}: " + "  ".join(row), flush=True)
