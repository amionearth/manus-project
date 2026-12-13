# voice_labeler

Offline module that turns an audio file into a transcript where **every sentence is labelled with who said it**. It is one module of a larger memory aid for people with dementia and talks to the other modules only through the JSON contract at the bottom of this page.

Everything runs locally on the CPU. After a one-time model download there are no network calls at all.

- **Diarization** — `pyannote/speaker-diarization-community-1` (pyannote.audio 4.2), using its `exclusive_speaker_diarization` output, which is the variant meant for matching speech-to-text timestamps.
- **Speech to text** — Whisper `small` through faster-whisper, `int8`, CPU, word timestamps. The model name is a config value.
- **Voice identification** — `pyannote/wespeaker-voxceleb-resnet34-LM` (256-dim embeddings, the WeSpeaker model cited by the community-1 model card). I chose it over the pipeline's built-in embeddings because the pipeline only exposes them as a config dict; a separate `Inference` instance gives one embedding per diarized speaker, which is exactly what voiceprint matching needs.
- **Storage** — one SQLite file, `voice_labeler.db`.

## 1. Setup (Windows, Python 3.12)

```powershell
cd voice-system
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Hugging Face licence step (one time)

The diarization model is **gated**: the authors require every user to accept their conditions before the weights can be downloaded.

1. Sign in at https://huggingface.co (free account).
2. Open https://huggingface.co/pyannote/speaker-diarization-community-1, fill in the short form ("Company/university", "Use case") and click **Agree and access repository**. The button only appears while you are logged in.
3. Create a **Read** token at https://huggingface.co/settings/tokens.
4. Make it available to the module as an environment variable, then open a new terminal:

```powershell
setx HF_TOKEN "hf_xxxxxxxxxxxxxxxxxxxx"
```

The token is only read from `HF_TOKEN` (or `HUGGING_FACE_HUB_TOKEN`) and is used only for the one-time download. Delete it from the settings page afterwards if you like; the module keeps working offline.

### Download the models once

```powershell
.\.venv\Scripts\python.exe -m voice_labeler preload
```

This fetches the diarization pipeline, the WeSpeaker embedding model and Whisper small into the Hugging Face cache (about 1.5 GB) and prints the load times.

## 2. Usage

```powershell
# 1. enroll the people you know (clean 20-30 s clips, one voice)
.\.venv\Scripts\python.exe -m voice_labeler enroll --name ami --relation self --audio clips\ami.wav
.\.venv\Scripts\python.exe -m voice_labeler enroll --name nik --relation "friend of ami" --audio clips\nik.wav

# 2. label a recording
.\.venv\Scripts\python.exe -m voice_labeler process recordings\visit.wav --captured-at 2026-12-12T18:30:00

# heavy work as a background job (returns a pid immediately)
.\.venv\Scripts\python.exe -m voice_labeler process recordings\visit.wav --background
# ...and cancel it between stages by creating the flag file
.\.venv\Scripts\python.exe -m voice_labeler process recordings\visit.wav --cancel-file stop.flag

# 3. the family names an unknown voice later
.\.venv\Scripts\python.exe -m voice_labeler rename p_unknown_voice_1 --name sarah --relation "daughter of ami"

# 4. privacy: delete a person and every voiceprint
.\.venv\Scripts\python.exe -m voice_labeler delete p_sarah

# inspect
.\.venv\Scripts\python.exe -m voice_labeler list-people
.\.venv\Scripts\python.exe -m voice_labeler calibrate
.\.venv\Scripts\python.exe -m voice_labeler render outputs\visit_20261212_183000.json
```

In Python:

```python
from voice_labeler import VoiceLabeler

lab = VoiceLabeler()                       # reads config.yaml
lab.enroll("ami", "self", "clips/ami.wav")
result = lab.process_audio("recordings/visit.wav", captured_at="2026-12-12T18:30:00")
print(result["utterances"][0]["display_label"], ":", result["utterances"][0]["text"])
```

## 3. How a file is processed

| Stage | What happens | Failure handling |
|---|---|---|
| load | decode to 16 kHz mono, SHA-256 of the file | fatal, `StageError("load")` |
| vad | Silero VAD (the onnx model bundled with faster-whisper) | fatal, `StageError("vad")`; under 0.3 s of speech the run stops here and no model is loaded |
| diarization | community-1 pipeline; exclusive output kept for labelling, regular output for embeddings and overlap | fatal, `StageError("diarization")` |
| stt | faster-whisper with word timestamps | non-fatal: speakers are still returned, the error is listed in `errors` |
| matching | one duration-weighted embedding per diarized speaker, compared with the voiceprints | fatal, `StageError("matching")` |
| utterances | words grouped by speaker, sentence ends and pauses split them; overlap marked | non-fatal, error listed in `errors` |

Every stage logs its own duration (`stage load: 0.04s`, `stage diarization: 21.1s`, ...), and `timings` in the JSON repeats them. The `voice_labeler.log` file keeps them after the terminal is closed.

### Matching rules

All thresholds live in `config.yaml`.

- All segments of one speaker are merged into **one embedding** (duration-weighted mean). Segments that overlap another speaker are skipped so mixed speech cannot pollute the voiceprint.
- `score >= identified_threshold` → `identified`.
- `uncertain_threshold <= score < identified_threshold` → `uncertain`; `best_guess` names the closest person but `name` stays empty, because a wrong name is worse than no name.
- `score < uncertain_threshold` → `unknown`, with a persistent ID `unknown_voice_N`. The embedding is stored, so the same stranger in a later file gets the same ID (measured: 0.955 similarity between two recordings of the same stranger).
- A speaker with **less than 3 s** of usable speech is always `uncertain`, even with a perfect score.
- Overlapping speech is flagged `overlap: true`; the utterance keeps the dominant speaker's label instead of guessing who else was talking.

### Speaker-count correction

On short, clean clips community-1 sometimes merges two people into one cluster (measured on the two-person test clip: 1 speaker). When the pipeline reports a single speaker, the module embeds every diarized turn with WeSpeaker, clusters them (average linkage, cosine), and re-runs the pipeline with the estimated count (maximum 4). This raised the two-speaker test clip from 55 % to 92 % correct labels. It roughly doubles the diarization time on the files where it triggers, which is why the RTF of those files is higher.

### Labels are resolved at read time

Transcripts store `person_id`, not the name. `display_label` in the JSON is a convenience copy; `render_transcript()` (CLI: `render`) re-reads the database and fills in the current name, so a transcript recorded before a `rename` shows the new name without reprocessing. `label_confidence` is the speaker's `match_score`.

### Voiceprint improvement over time

`adaptive_voiceprint.enabled: true` averages a new embedding into a person's voiceprint, but only when the match score is at least `min_score` (0.90) and the person has fewer than `max_prints_per_person` prints. Off by default.

## 4. Configuration (`config.yaml`)

| Key | Default | Meaning |
|---|---|---|
| `diarization.model` | `pyannote/speaker-diarization-community-1` | diarization pipeline |
| `diarization.use_exclusive` | `true` | use `exclusive_speaker_diarization` for labelling |
| `diarization.min_speakers` / `max_speakers` | `null` | fixed bounds; `null` = automatic |
| `diarization.clustering_threshold` | `null` | VBx threshold override (higher = more speakers) |
| `diarization.split_single_speaker` | `true` | re-estimate when only one speaker is found |
| `diarization.split_similarity_threshold` | `0.30` | turns below this similarity are different people |
| `diarization.max_speakers_auto` | `4` | upper limit for the correction |
| `embedding.model` | `pyannote/wespeaker-voxceleb-resnet34-LM` | voiceprint model |
| `embedding.min_segment_s` | `0.25` | shorter segments are ignored for embeddings |
| `stt.model` | `small` | any faster-whisper model name |
| `stt.compute_type` | `int8` | CPU quantisation |
| `stt.language` | `null` | `null` = auto-detect |
| `vad.*` | see file | Silero VAD tuning |
| `matching.identified_threshold` | `0.42` | calibrated on this machine |
| `matching.uncertain_threshold` | `0.30` | middle band |
| `matching.min_speech_s` | `3.0` | below this always `uncertain` |
| `matching.unknown_reuse_threshold` | `0.45` | same stranger keeps his ID |
| `adaptive_voiceprint.*` | disabled | optional voiceprint averaging |
| `utterances.max_gap_s` | `0.60` | longer pause starts a new utterance |
| `storage.db_path` / `output_dir` | `voice_labeler.db` / `outputs` | relative to this folder |
| `logging.level` / `file` | `INFO` / `voice_labeler.log` | logging |

## 5. Calibration

The thresholds above are not guesses. `calibrate` compares every stored voiceprint with every other one and prints same-speaker and different-speaker similarity ranges:

```powershell
.\.venv\Scripts\python.exe -m voice_labeler calibrate
```

On this laptop, with the synthetic test voices, the numbers were: same speaker 0.57–0.60, different speakers 0.01–0.27 (per-turn comparison of short clips: same 0.48, different 0.04). `identified_threshold` is therefore 0.42, above the highest different-speaker score and below the lowest same-speaker score.

**Re-run calibrate with real recordings before deployment** — microphone recordings usually score higher than synthetic ones, and a higher threshold makes false names less likely. If `calibrate` suggests a value, put it in `config.yaml` and re-run the evaluation.

## 6. Tests and measured results

```powershell
# fast unit tests (no models, ~1 s)
.\.venv\Scripts\python.exe -m pytest tests\test_unit.py -q

# full evaluation on the ground-truth clips (several minutes, CPU)
.\.venv\Scripts\python.exe tests\run_eval.py

# integration tests with the real models
$env:RUN_SLOW="1"; .\.venv\Scripts\python.exe -m pytest tests\test_integration.py -q
```

The test clips are **synthetic**: every dialogue turn was generated separately with a distinct text-to-speech voice (ami, Nik, and a stranger), then assembled with known offsets by `tests/make_test_audio.py`, which also writes `tests/audio/ground_truth.json`. No real microphone recordings were available. Accuracy is measured against those exact offsets, not against the module's own output.

| Clip | What it tests | Result |
|---|---|---|
| `turns_test.wav` (22.8 s) | two enrolled speakers in turns | **11/12 labels correct (92 %)**, both identified (0.71 / 0.72), RTF 2.4, peak RAM 2.6 GB |
| `short_test.wav` (6.8 s) | sub-1 s utterances | one merged 5.3 s utterance, `uncertain`, no name given (correct by the 3 s rule), RTF 1.3 |
| `stranger_test.wav` (19.8 s) | ami + stranger + Nik | **6/8 (75 %)**: stranger = `unknown_voice_1`, Nik identified; ami's 2.2 s is under 3 s so `uncertain`, RTF 3.0 |
| `overlap_test.wav` (22.8 s) | stranger talking over both | **9/14 (64 %)**, 7 utterances flagged `overlap`, RTF 2.5 |
| `noisy_test.wav` (22.8 s, 10 dB SNR) | white noise | **11/12 (92 %)**, both identified, RTF 1.9 |
| `silence_test.wav` (4 s) | silence only | 0 speakers, 0 utterances, **RTF 0.01** — no model was loaded |

Overall, measured on this laptop (CPU, no GPU):

- Correct labels: **37 / 46 evaluated utterances = 80.4 %**. Four utterances that straddle a speaker change are excluded.
- A stranger was wrongly given a known name in **4 of 8** stranger utterances — all four inside the overlap clip, where the stranger talks at the same time as ami and Nik.
- 9 utterances were left `uncertain` rather than guessed.
- Realtime factor **1.85 mean** (1.3–3.0); peak RAM **2.6 GB**.
- Model load: 17.7 s diarization, 0.5 s embedding, 1.9 s Whisper (cached).

### End-to-end run with local models only (Kokoro → diarization → STT → Kokoro)

Full report: [`LOCAL_TTS_E2E_REPORT.md`](LOCAL_TTS_E2E_REPORT.md). Summary: test audio was generated on this CPU by `hexgrad/Kokoro-82M` (`tests/make_local_tts_audio.py`), three distinct voices, a 40.3 s eight-turn conversation with an unenrolled third voice in the middle. The pipeline ran four times with real pyannote community-1, WeSpeaker and Whisper small.

- Both enrolled speakers were identified with consistent keys: ami 0.937 (12.8 s), nik 0.875 (14.6 s).
- **12/14 utterances correct (85.7 %)**; the two errors are the unenrolled stranger being given nik's name. With the speaker count forced to 3 the stranger got its own cluster but was still named nik at 0.581, above the 0.42 threshold — the main weakness this test exposes.
- Speaker changes detected within ±0.16 s of the true start; turn ends 0.5–0.8 s early (Whisper's last word timestamp, not the end of speech).
- RTF 2.1–2.4, peak RAM 2.26 GB, deterministic across runs.
- `tests/outputs_local/readback.wav` is the transcript read aloud by Kokoro, each utterance announced with its speaker label in that person's voice.

## 7. Known weaknesses

- **Synthetic test voices.** All numbers come from TTS voices, not real people in a room. Real speech, room echo and a moving microphone will behave differently; recalibrate with real clips.
- **Speaker-count errors.** community-1 merges or splits speakers on short clips; the correction helps (55 % → 92 % on the two-speaker clip) but a merged stranger can still hide inside an enrolled speaker.
- **Overlap.** Overlapping speech is flagged, not separated. In the overlap test the stranger's words inside the overlap region are still attributed to the enrolled speaker who dominates the segment, which is exactly the "wrongly named stranger" count in the results.
- **Boundary errors.** Utterances that straddle a speaker change are assigned to the dominant speaker; about one utterance per file is affected.
- **CPU speed.** Diarization is the bottleneck: roughly 1.3–3.5× realtime on this laptop (RTF 3.5 when the speaker-count correction triggers). Fine for background processing, too slow for live captioning on this hardware.
- **Threshold sensitivity.** 0.42/0.30 were set from a small number of voices; with one enrolled clip per person a single bad clip can dominate the centroid.
- **Short utterances** are deliberately never named (< 3 s → `uncertain`), so quick replies like "Yes." stay unlabelled.
- **Language.** Whisper small auto-detects language; the module was tested in English only.
- **Unknown IDs are global.** `unknown_voice_1` is one person; if two different strangers appear in separate files they may get different IDs (correct but noisy) or be merged if they sound alike.

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `repository is private or gated` | licence not accepted, or `HF_TOKEN` not set in this terminal |
| `Warning: You are sending unauthenticated requests` | only a warning; models are already cached |
| First `process` takes ~20 s longer | models are loading; run `preload` once, or keep one process alive and reuse the `VoiceLabeler` object |
| `StageError("diarization")` | the pipeline failed; the log line names the stage, the JSON is not written |
| Very slow on long files | set `stt.compute_type: int8` (default), `stt.model: base`, or run with `--background` |

## 9. Output contract

`process_audio` returns this dict and also writes it to `outputs/<file>_<timestamp>.json`:

```json
{
  "module": "voice_labeler", "version": "0.1",
  "source": {"audio_path": "...", "captured_at": "ISO time or null",
             "duration_s": 0.0, "sha256": "..."},
  "speakers": [{"speaker_key": "SPEAKER_00", "person_id": "p_ami",
                "name": "ami", "relation": "self",
                "display_label": "ami",
                "status": "identified|uncertain|unknown",
                "match_score": 0.0, "best_guess": null,
                "total_speech_s": 0.0}],
  "utterances": [{"id": 1, "start": 0.0, "end": 0.0,
                  "speaker_key": "SPEAKER_00", "person_id": "p_ami",
                  "display_label": "ami", "text": "...",
                  "label_confidence": 0.0, "overlap": false}],
  "timings": {"vad_s": 0.0, "diarization_s": 0.0, "stt_s": 0.0,
              "matching_s": 0.0, "realtime_factor": 0.0},
  "errors": []
}
```

Two notes for the integrator:

- `errors` is an extra key (empty list when everything worked). It lists stages that failed but did not stop the run, e.g. `{"stage": "stt", "error": "..."}`.
- `display_label` is a cached label. The authoritative name comes from `person_id`; call `render_transcript(path)` (or the `render` CLI command) to refresh old transcripts after a rename.
