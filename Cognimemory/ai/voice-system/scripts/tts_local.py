"""Local text-to-speech with Kokoro-82M (hexgrad/Kokoro-82M), running on this CPU.

Usage:
    python scripts/tts_local.py --voice af_heart --text "Hello there" --out hi.wav
    python scripts/tts_local.py --script script.json --out dialogue.wav
    python scripts/tts_local.py --transcript outputs/visit.json --out narrated.wav

`--transcript` reads a voice_labeler transcript aloud: every utterance is
preceded by its speaker label ("ami says: ..."), spoken in that speaker's voice.

Voices used in the tests (American/British English):
    ami      af_heart    (warm female)
    nik      am_michael  (male)
    stranger bm_george   (British male, clearly different)
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf

SAMPLE_RATE = 24_000
DEFAULT_VOICES = {
    "ami": "af_heart",
    "nik": "am_michael",
    "stranger": "bm_george",
    "narrator": "af_bella",
}
VOICE_LANG = {"af": "a", "am": "a", "bf": "b", "bm": "b", "ef": "e", "ff": "f", "hf": "h", "if": "i", "jf": "j", "pf": "p", "zf": "z"}


class KokoroTTS:
    """Loads one Kokoro pipeline per language code and reuses it."""

    def __init__(self):
        self._pipelines: dict[str, object] = {}
        self.load_time_s: float | None = None

    def _pipeline(self, voice: str):
        from kokoro import KPipeline

        lang = VOICE_LANG.get(voice[:2], "a")
        if lang not in self._pipelines:
            t0 = time.perf_counter()
            self._pipelines[lang] = KPipeline(lang_code=lang)
            self.load_time_s = (self.load_time_s or 0.0) + time.perf_counter() - t0
        return self._pipelines[lang]

    def synth(self, text: str, voice: str = "af_heart", speed: float = 1.0) -> np.ndarray:
        pipeline = self._pipeline(voice)
        chunks = []
        for _, _, audio in pipeline(text, voice=voice, speed=speed):
            chunks.append(np.asarray(audio, dtype=np.float32))
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks)

    def save(self, audio: np.ndarray, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
        return path


def narrate_transcript(tts: KokoroTTS, transcript: dict, voices: dict[str, str], gap_s: float = 0.5) -> tuple[np.ndarray, list[dict]]:
    """Read a transcript aloud, naming the speaker before each utterance."""
    parts: list[np.ndarray] = [np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)]
    log: list[dict] = []
    for utt in transcript.get("utterances", []):
        label = utt.get("display_label") or "unknown"
        voice = voices.get(label, voices.get("narrator", "af_bella"))
        said = f"{label} says. {utt['text']}"
        t0 = time.perf_counter()
        audio = tts.synth(said, voice=voice)
        log.append({
            "utterance_id": utt["id"], "label": label, "voice": voice,
            "text": said, "audio_s": round(len(audio) / SAMPLE_RATE, 2),
            "synth_s": round(time.perf_counter() - t0, 2),
        })
        parts.append(audio)
        parts.append(np.zeros(int(gap_s * SAMPLE_RATE), dtype=np.float32))
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32), log


def main() -> int:
    parser = argparse.ArgumentParser(description="Local Kokoro TTS")
    parser.add_argument("--voice", default="af_heart")
    parser.add_argument("--text")
    parser.add_argument("--script", help="JSON list of {speaker, text}")
    parser.add_argument("--transcript", help="voice_labeler transcript JSON to read aloud")
    parser.add_argument("--voices", default=json.dumps(DEFAULT_VOICES), help="JSON map label -> kokoro voice")
    parser.add_argument("--out", required=True)
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()

    tts = KokoroTTS()
    voices = json.loads(args.voices)
    t_start = time.perf_counter()

    if args.transcript:
        data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
        audio, log = narrate_transcript(tts, data, voices)
        meta = {"mode": "transcript", "utterances": log}
    elif args.script:
        script = json.loads(Path(args.script).read_text(encoding="utf-8"))
        chunks = []
        log = []
        for line in script:
            voice = voices.get(line["speaker"], line.get("voice", args.voice))
            t0 = time.perf_counter()
            a = tts.synth(line["text"], voice=voice, speed=args.speed)
            log.append({"speaker": line["speaker"], "voice": voice, "audio_s": round(len(a) / SAMPLE_RATE, 2),
                        "synth_s": round(time.perf_counter() - t0, 2)})
            chunks.append(a)
            chunks.append(np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32))
        audio = np.concatenate(chunks)
        meta = {"mode": "script", "lines": log}
    else:
        audio = tts.synth(args.text or "", voice=args.voice, speed=args.speed)
        meta = {"mode": "text", "voice": args.voice}

    tts.save(audio, args.out)
    meta.update({
        "model": "hexgrad/Kokoro-82M (kokoro 0.9.4)",
        "out": str(args.out),
        "duration_s": round(len(audio) / SAMPLE_RATE, 2),
        "wall_s": round(time.perf_counter() - t_start, 2),
        "load_s": round(tts.load_time_s or 0.0, 2),
    })
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
