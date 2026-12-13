# MODEL_INVENTORY

Every model COMEM can call, where it lives, and whether it was actually exercised in this
session. "Verified" means it produced output on real input during this build; nothing here
is simulated.

## Voice pipeline (via `voice-system`)

| Stage | Model | Runtime | Local location | Verified |
| --- | --- | --- | --- | --- |
| VAD | pyannote segmentation (bundled with the diarization pipeline) | torch, CPU | HF cache | Yes — 23.64 s speech in a 28.76 s clip |
| Diarization | `pyannote/speaker-diarization-community-1` | torch, CPU | HF cache | Yes — 13 turns, 2 speakers |
| STT | faster-whisper `small`, int8 | CTranslate2, CPU | HF cache | Yes — 85 words, language `en` |
| Speaker embedding | `pyannote/wespeaker-voxceleb-resnet34-LM` (fallback `pyannote/embedding`) | torch, CPU | HF cache | Yes — scores 0.576 (ami), 0.597 (nik) |
| Matching | cosine + threshold 0.42 (uncertain 0.30) | in-module | `voice-system\tests\eval.db` | Yes — both speakers identified |

## Live speech input (COMEM's fast path)

| Model | Runtime | Location | Verified |
| --- | --- | --- | --- |
| faster-whisper `small`, int8, beam 1, VAD on | CTranslate2, CPU | HF cache | Yes — a synthesized question was transcribed exactly and answered in 16.0 s total (model load included). Audio is decoded by `comem/live_stt.py::decode_audio` (soundfile, PyAV fallback) because faster-whisper 1.2.1 is incompatible with PyAV 19 |

## Face (via `face_identifier`)

| Stage | Model | Runtime | Location | Verified |
| --- | --- | --- | --- | --- |
| Detection | YuNet `face_detection_yunet_2023mar.onnx` | OpenCV DNN, CPU | `face_identifier\models\` | Yes — one face detected on the sample capture |
| Recognition | SFace `face_recognition_sface_2021dec.onnx` | OpenCV DNN, CPU | `face_identifier\models\` | Ran; returned `unknown` because the gallery has **no enrolled people** |

Model folder size: 37.1 MB (3 files). The face gallery must be populated with
`python -m comem enroll-face` before names can be returned.

## Memory (via `memory_core`)

| Model | Status |
| --- | --- |
| `LiquidAI/LFM2.5-1.2B-Instruct` (chat), `LFM2.5-Embedding-350M`, `LFM2-2.6B-Transcript`, `LFM2.5-8B-A1B` (night linker) | **Not running.** No llama.cpp server on `127.0.0.1:8080/8081`; COMEM therefore uses memory_core's hash-embedding fallback and template answers. Retrieval and abstention still come from memory_core. |

## Browser speech output

| Component | Runtime | Verified |
| --- | --- | --- |
| `window.speechSynthesis` (Web Speech API) | Windows speech voices via Edge/Chrome | Called in the UI; audible output could not be confirmed in this headless check (UNVERIFIED) |

## Declared but NOT implemented in this build

| Component | Status |
| --- | --- |
| Photo understanding / VLM ("who is in this photo?") | NOT IMPLEMENTED — faces are recognized; scene understanding is not |
| YAMNet / sound-event tagging | NOT IMPLEMENTED |
| Server-side TTS model (Kokoro/Kitten) | NOT IMPLEMENTED in COMEM; the earlier standalone TTS work is not wired in |
| Malayalam STT/TTS | UNVERIFIED — faster-whisper `small` was never tested on Malayalam here |

## Configuration that selects models

- `config.yaml → modules.voice_labeler.config` → `voice-system\tests\eval_config.yaml`
  (diarization model, STT model, thresholds, evaluation voice DB).
- `config.yaml → modules.face_identifier.config` → `face_identifier\config.yaml`
  (YuNet/SFace paths, cosine threshold 0.55, quality gates).
- `config.yaml → modules.memory_core.config` → `memory_core\config.yaml`
  (LFM endpoints, retrieval weights, abstain threshold 2.0).
