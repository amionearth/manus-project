"""Audio loading, hashing and voice-activity detection.

Everything runs on CPU, mono, 16 kHz float32, which is what both pyannote and
faster-whisper expect.
"""
from __future__ import annotations

import hashlib
import logging
import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np

log = logging.getLogger("voice_labeler.audio")

TARGET_SR = 16_000


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _decode_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
    """Fallback decoder for formats libsndfile cannot read (m4a, mp4, opus ...)."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(TARGET_SR), tmp_path],
            check=True,
            capture_output=True,
        )
        import soundfile as sf

        data, sr = sf.read(tmp_path, dtype="float32", always_2d=False)
        return np.asarray(data), int(sr)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _resample(audio: np.ndarray, sr: int, target: int = TARGET_SR) -> np.ndarray:
    if sr == target:
        return audio.astype(np.float32, copy=False)
    from math import gcd

    from scipy.signal import resample_poly

    g = gcd(sr, target)
    return resample_poly(audio, target // g, sr // g).astype(np.float32)


def load_audio(path: str | Path, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
    """Return (mono float32 waveform, sample_rate)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"audio file not found: {path}")
    try:
        import soundfile as sf

        data, sr = sf.read(str(path), dtype="float32", always_2d=False)
        if getattr(data, "ndim", 1) > 1:
            data = data.mean(axis=1)
        return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr
    except Exception as exc:  # noqa: BLE001 - libsndfile raises many types
        log.debug("soundfile failed for %s (%s); trying ffmpeg", path, exc)
        data, sr = _decode_with_ffmpeg(path)
        if data.ndim > 1:
            data = data.mean(axis=1)
        return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr


# --------------------------------------------------------------------------- VAD
def _silero_segments(audio: np.ndarray, sr: int, vad_cfg: dict) -> list[dict] | None:
    """Silero VAD via the onnx model that ships inside faster-whisper."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        options = VadOptions(
            threshold=float(vad_cfg["threshold"]),
            min_speech_duration_ms=int(vad_cfg["min_speech_duration_ms"]),
            min_silence_duration_ms=int(vad_cfg["min_silence_duration_ms"]),
            max_speech_duration_s=float(vad_cfg["max_speech_duration_s"]),
            speech_pad_ms=int(vad_cfg["speech_pad_ms"]),
        )
        raw = get_speech_timestamps(audio, options, sampling_rate=sr)
        return [{"start": r["start"] / sr, "end": r["end"] / sr} for r in raw]
    except Exception as exc:  # noqa: BLE001
        log.warning("Silero VAD unavailable (%s); falling back to energy VAD", exc)
        return None


def _energy_segments(audio: np.ndarray, sr: int, vad_cfg: dict) -> list[dict]:
    """Cheap fallback VAD: 30 ms frames, adaptive noise floor."""
    frame = int(0.03 * sr)
    n = len(audio) // frame
    if n == 0:
        return []
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-12)
    floor = float(np.percentile(db, 10))
    threshold = max(floor + 8.0, -55.0)
    active = db > threshold
    segments: list[dict] = []
    start = None
    for i, flag in enumerate(active):
        t = i * frame / sr
        if flag and start is None:
            start = t
        elif not flag and start is not None:
            segments.append({"start": start, "end": t})
            start = None
    if start is not None:
        segments.append({"start": start, "end": len(audio) / sr})
    # drop very short blips
    min_len = vad_cfg["min_speech_duration_ms"] / 1000.0
    return [s for s in segments if s["end"] - s["start"] >= min_len]


def detect_speech(audio: np.ndarray, sr: int, vad_cfg: dict) -> list[dict]:
    segments = _silero_segments(audio, sr, vad_cfg)
    if segments is None:
        segments = _energy_segments(audio, sr, vad_cfg)
    return segments


def total_speech_s(segments: list[dict]) -> float:
    """Union length of speech segments (overlaps counted once)."""
    if not segments:
        return 0.0
    ordered = sorted((s["start"], s["end"]) for s in segments)
    total, cur_s, cur_e = 0.0, ordered[0][0], ordered[0][1]
    for s, e in ordered[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return total


def audio_duration_s(path: str | Path) -> float:
    import soundfile as sf

    try:
        info = sf.info(str(path))
        return float(info.frames) / float(info.samplerate)
    except Exception:  # noqa: BLE001
        audio, sr = load_audio(path)
        return len(audio) / sr


def is_finite(x: float) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
