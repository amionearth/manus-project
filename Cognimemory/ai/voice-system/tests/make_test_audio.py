"""Build the evaluation clips with EXACT ground-truth timings.

Each dialogue turn was synthesised as its own file, so the moment a turn is
placed into a test clip is known to the sample. That gives honest metrics
instead of comparing the module with its own diarization output.

Outputs (tests/audio/):
    turns_test.wav        ami and nik in turns                 (both enrolled)
    stranger_test.wav     ami, a stranger, nik                 (stranger unknown)
    overlap_test.wav      turns_test + stranger talking over it
    noisy_test.wav        turns_test + white noise (~10 dB SNR)
    short_test.wav        sub-1s utterances only               (always uncertain)
    silence_test.wav      4 s of silence                       (must be free)
    ground_truth.json     per file: [{start, end, speaker}]
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 16_000
AUDIO = Path(__file__).resolve().parent / "audio"
TURNS = AUDIO / "turns"
GAP = 0.8
LEAD = 0.4


def load(path: Path) -> np.ndarray:
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if sr != SR:
        from scipy.signal import resample_poly

        from math import gcd

        g = gcd(sr, SR)
        data = resample_poly(data, SR // g, sr // g).astype(np.float32)
    return np.asarray(data, dtype=np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.float32)


def assemble(items: list[tuple[str, str]]) -> tuple[np.ndarray, list[dict]]:
    """items = [(speaker, clip_name)] -> (waveform, ground truth intervals)."""
    parts: list[np.ndarray] = [silence(LEAD)]
    t = LEAD
    truth: list[dict] = []
    for speaker, clip in items:
        audio = load(TURNS / f"{clip}.wav") if (TURNS / f"{clip}.wav").exists() else load(AUDIO / f"{clip}.wav")
        parts.append(audio)
        truth.append({"start": round(t, 3), "end": round(t + len(audio) / SR, 3), "speaker": speaker})
        parts.append(silence(GAP))
        t += len(audio) / SR + GAP
    return np.concatenate(parts), truth


def save(path: Path, audio: np.ndarray) -> None:
    sf.write(str(path), audio, SR, subtype="PCM_16")
    print(f"wrote {path.name}: {len(audio) / SR:.2f}s")


def main() -> None:
    truth: dict[str, list[dict]] = {}

    dialogue = [("ami", "ami_1"), ("nik", "nik_1"), ("ami", "ami_2"),
                ("nik", "nik_2"), ("ami", "ami_3"), ("nik", "nik_3")]
    turns, truth["turns_test.wav"] = assemble(dialogue)
    save(AUDIO / "turns_test.wav", turns)

    stranger, truth["stranger_test.wav"] = assemble([("ami", "ami_1"), ("stranger", "stranger"), ("nik", "nik_1")])
    save(AUDIO / "stranger_test.wav", stranger)

    # stranger starts at 3.0 s and talks over the enrolled speakers
    stranger_voice = load(AUDIO / "stranger.wav")[: int(12 * SR)]
    mixed = turns.copy()
    start = int(3.0 * SR)
    end = min(len(mixed), start + len(stranger_voice))
    mixed[start:end] = np.clip(mixed[start:end] + 0.9 * stranger_voice[: end - start], -1, 1)
    save(AUDIO / "overlap_test.wav", mixed)
    truth["overlap_test.wav"] = truth["turns_test.wav"] + [{"start": 3.0, "end": round(end / SR, 3), "speaker": "stranger"}]

    rng = np.random.default_rng(7)
    speech_rms = float(np.sqrt(np.mean(turns ** 2)))
    snr_db = 10.0
    noise_rms = speech_rms / (10 ** (snr_db / 20))
    noise = rng.normal(0, noise_rms, len(turns)).astype(np.float32)
    save(AUDIO / "noisy_test.wav", np.clip(turns + noise, -1, 1))
    truth["noisy_test.wav"] = truth["turns_test.wav"]

    short, truth["short_test.wav"] = assemble([("ami", "ami_short"), ("nik", "nik_short"), ("ami", "ami_short")])
    save(AUDIO / "short_test.wav", short)

    silence_clip = silence(4.0)
    save(AUDIO / "silence_test.wav", silence_clip)
    truth["silence_test.wav"] = []

    with open(AUDIO / "ground_truth.json", "w", encoding="utf-8") as fh:
        json.dump(truth, fh, indent=2)
    print("ground truth written")


if __name__ == "__main__":
    main()
