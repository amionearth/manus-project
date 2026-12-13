"""One-time model download + API introspection for voice_labeler.

Downloads:
  * pyannote/speaker-diarization-community-1 (diarization pipeline, gated)
  * pyannote/wespeaker-voxceleb-resnet34-LM (speaker embedding, ungated)
  * faster-whisper Whisper small (int8)

Writes a short introspection report so the module can be written against the
real API of the installed versions instead of guesses.
"""
import json
import os
import sys
import time

import torch


def get_token() -> str | None:
    for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        v = os.environ.get(key)
        if v:
            return v.strip()
    return None


def main() -> int:
    report: dict = {"versions": {}, "pipeline": {}, "embedding": {}, "whisper": {}}
    import pyannote.audio
    import faster_whisper

    report["versions"] = {
        "pyannote.audio": pyannote.audio.__version__,
        "faster_whisper": faster_whisper.__version__,
        "torch": torch.__version__,
    }
    token = get_token()
    print(f"[download] HF token found: {bool(token)}", flush=True)
    if not token:
        print("[download] ERROR: no HF token in environment", flush=True)
        return 2

    # --- 1. diarization pipeline -------------------------------------------
    from pyannote.audio import Pipeline

    t0 = time.time()
    pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-community-1", token=token
    )
    report["pipeline"]["class"] = type(pipeline).__name__
    for attr in ("parameters", "default_parameters"):
        try:
            val = getattr(pipeline, attr, None)
            if callable(val):
                val = val()
            report["pipeline"][attr] = {k: str(v) for k, v in dict(val or {}).items()}
        except Exception as exc:  # noqa: BLE001
            report["pipeline"][attr] = f"<error: {exc!r}>"
    report["pipeline"]["attrs"] = [a for a in dir(pipeline) if not a.startswith("__")]
    import inspect

    report["pipeline"]["call_signature"] = str(inspect.signature(pipeline.__call__))
    report["pipeline"]["instantiate_signature"] = str(inspect.signature(pipeline.instantiate))
    # which sub-models does it hold?
    report["pipeline"]["has_speaker_embedding"] = hasattr(pipeline, "_speaker_embedding") or hasattr(pipeline, "speaker_embedding")
    for attr in ("_speaker_embedding", "speaker_embedding", "_segmentation", "segmentation", "_clustering", "clustering"):
        obj = getattr(pipeline, attr, None)
        if obj is not None:
            report["pipeline"][attr] = f"{type(obj).__name__}"
    report["pipeline"]["download_s"] = round(time.time() - t0, 1)
    print(f"[download] diarization pipeline loaded in {report['pipeline']['download_s']}s", flush=True)

    # --- 2. speaker embedding model ----------------------------------------
    from pyannote.audio import Inference, Model

    t0 = time.time()
    try:
        emb_model = Model.from_pretrained(
            "pyannote/wespeaker-voxceleb-resnet34-LM", token=token
        )
        report["embedding"]["model"] = "pyannote/wespeaker-voxceleb-resnet34-LM"
    except Exception as exc:  # noqa: BLE001
        report["embedding"]["wespeaker_error"] = repr(exc)
        emb_model = Model.from_pretrained("pyannote/embedding", token=token)
        report["embedding"]["model"] = "pyannote/embedding (fallback)"
    emb_inference = Inference(emb_model, window="whole", device=torch.device("cpu"))
    probe = torch.zeros(1, 16000 * 3)
    vec = emb_inference({"waveform": probe, "sample_rate": 16000})
    report["embedding"]["dim"] = int(vec.shape[0])
    report["embedding"]["load_s"] = round(time.time() - t0, 1)
    print(f"[download] embedding model {report['embedding']['model']} dim={report['embedding']['dim']}", flush=True)

    # --- 3. whisper small ---------------------------------------------------
    t0 = time.time()
    from faster_whisper import WhisperModel

    wm = WhisperModel("small", device="cpu", compute_type="int8")
    del wm
    report["whisper"] = {"model": "small", "load_s": round(time.time() - t0, 1)}
    print(f"[download] whisper small ready in {report['whisper']['load_s']}s", flush=True)

    out = os.path.join(os.path.dirname(__file__), "download_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(f"[download] report written to {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
