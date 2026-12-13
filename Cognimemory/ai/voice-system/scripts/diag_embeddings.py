"""Diagnose embedding similarity: enrollment clip vs speakers inside a test file."""
import os
import sys

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pyannote.core import Segment  # noqa: E402

from voice_labeler.audio import detect_speech, load_audio, total_speech_s  # noqa: E402
from voice_labeler.config import Config  # noqa: E402
from voice_labeler.db import normalize  # noqa: E402
from voice_labeler.models import ModelManager  # noqa: E402

cfg = Config.load()
mm = ModelManager.get(cfg)
inf = mm.embedding_inference()
base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"


def emb_file(path):
    audio, sr = load_audio(path)
    segs = detect_speech(audio, sr, cfg.data["vad"])
    pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segs]
    clean = np.concatenate(pieces)
    d = {"waveform": torch.from_numpy(clean).unsqueeze(0), "sample_rate": sr}
    return normalize(np.asarray(inf(d)))


def emb_segments(path, segments):
    audio, sr = load_audio(path)
    d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
    vecs, ws = [], []
    for s, e in segments:
        v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
        vecs.append(v)
        ws.append(e - s)
    return normalize(np.average(np.stack(vecs), axis=0, weights=ws))


enroll = {
    "ami": emb_file(os.path.join(base, "enroll_ami.wav")),
    "nik": emb_file(os.path.join(base, "enroll_nik.wav")),
    "stranger": emb_file(os.path.join(base, "stranger.wav")),
}

convo = os.path.join(base, "convo_ami_nik.wav")
# diarization turns taken from the probe run
spk = {
    "SPK00": [(1.23, 4.79), (9.63, 13.08), (15.22, 16.5), (17.4, 22.9)],
    "SPK01": [(5.45, 9.38), (13.68, 14.48), (23.5, 28.3)],
}
infile = {k: emb_segments(convo, v) for k, v in spk.items()}

names = list(enroll) + list(infile)
vecs = {**enroll, **infile}
print("\nCosine similarity matrix")
print("           " + "".join(f"{n:>10}" for n in names))
for a in names:
    row = "".join(f"{float(np.dot(vecs[a], vecs[b])):10.3f}" for b in names)
    print(f"{a:<10} {row}")

print("\nPer-segment embeddings of the convo file:")
audio, sr = load_audio(convo)
d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
for label, segs in spk.items():
    for s, e in segs:
        v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
        print(
            f"  {label} {s:6.2f}-{e:6.2f}: ami={float(np.dot(v, enroll['ami'])):.3f}"
            f" nik={float(np.dot(v, enroll['nik'])):.3f} str={float(np.dot(v, enroll['stranger'])):.3f}"
        )
