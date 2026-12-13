# MODULE_DOCS.md — `voice_labeler`

## 0. Document header

| Item | Value |
|---|---|
| Module name | `voice_labeler` |
| Version | `0.1` (the string `VERSION` in `voice_labeler/pipeline.py:40`) |
| Date written | 2026-12-12 |
| Written by | Manus, an AI agent, working with the user ("ami") on his Windows laptop |
| Git commit hash | no git — the folder is not a git repository |
| Operating system tested | Windows 11 (build `10.0.26300`), `platform.platform()` = `Windows-11-10.0.26300-SP0` |
| Python | 3.12.10, in a virtual environment at `voice-system\.venv` |
| Hardware tested | the user's laptop, **no GPU** (`torch.cuda.is_available()` = `False`), CPU-only inference, `torch 2.15.0+cpu` |

Where the code lives: `C:\Users\LENOVO\Desktop\project\manus\voice-system\`.
Throughout this document, paths like `voice_labeler/pipeline.py:164-276` are relative to that folder, and the numbers are line numbers in the file as it exists now.

How this document was produced: I read every source file again from top to bottom, and I ran the commands and tests listed in section 11 while writing it. Anything I did not run is marked **NOT RUN**. Anything I could not check is marked **UNVERIFIED**.

---

## 1. The big picture

### 1.1 What the whole project is

The project is an **offline, local-first AI memory aid for people with dementia**. A wearable device (for now, a phone standing in for it) records audio and takes photos during the day. A laptop does all the AI work with **no cloud connection at all**. The system remembers what happened, who was there and what was said. The person with dementia can ask "who is this?", "what is this?" or "what did I do yesterday?", and family members can chat with them, set reminders and put names to unknown faces.

The laptop has no real GPU and about 14 GB of RAM, so the models must be small and the heavy work must run in the background when the machine is idle, pausing whenever the patient asks a live question.

### 1.2 Where this module sits

`voice_labeler` is the **ear** of the system. It receives one audio file (a stretch of recorded conversation) and returns a transcript in which every sentence is labelled with **who said it**. It knows people by the sound of their voice, because each known person has been enrolled once from a clean 20–30 second recording.

It does **not** decide what the conversation was about, it does not create calendar events, it does not speak, and it does not take photos. It produces a transcript and stores a small database of people and their voiceprints. Other modules read that.

### 1.3 Neighbour modules

I only describe the interface; I do not know how these modules work inside, and most of them do not exist yet in this folder.

| Neighbour module | Direction | What is exchanged | Format |
|---|---|---|---|
| capture app (phone) | into `voice_labeler` | one recorded audio file per conversation, plus the time it was recorded | a file path on the laptop's disk (`.wav`, `.m4a`, `.mp3`, `.ogg` …) and an ISO-8601 timestamp string passed as `captured_at` |
| `memory_core` | out of `voice_labeler` | the finished transcript: who spoke, when, and the words | the transcript JSON described in section 3, either the Python `dict` returned by `process_audio` or the `.json` file it saves |
| family portal | into `voice_labeler` | a human name and relation for an unknown voice; deletion of a person | calls to `rename_person` / `delete_person`, or the CLI commands `rename` / `delete` |
| integration / scheduler | into `voice_labeler` | "process this file now", "cancel it", "tell me how loaded you are" | Python calls to `VoiceLabeler.process_audio(...)` with a `threading.Event` for cancellation, or `python -m voice_labeler process ... --background` |
| live assistant | possibly into `voice_labeler` | the patient's own live question would need speech-to-text; this module *could* serve it but was not built for low latency | **UNVERIFIED** — nothing in this module is real-time; see section 13.5 |
| `face_identifier` | shared convention only | the same `person_id` should mean the same person in both modules | **not implemented** — there is no code linking faces to `person_id`; this is a decision for the integrator (section 13.7) |
| `reminders`, `photo_understanding`, `audio events and safety` | none | no direct interface | – |

`voice_labeler` never calls another module. Nothing imports it except its own tests and the scripts in `scripts/`. That is deliberate: it must work alone.

---

## 2. What this module does, in plain language

You give it an audio file. It finds where speech is (and ignores silence and noise), works out **how many different voices** are in the file and **which stretches of time belong to which voice** (this is called *diarization*), turns the words into text, and then compares each voice with the voices it already knows. For each voice it either says "this is ami", "this might be ami but I am not sure", or "I do not know who this is" and gives that stranger a permanent label like `unknown_voice_1` so the same stranger keeps the same label next time. Finally it cuts the transcript into sentences and attaches one speaker label to each sentence.

A sentence spoken by someone it is not sure about gets **no name at all** — only the field `best_guess` mentions the candidate. The idea is that in a memory aid, saying nothing is safer than saying the wrong name.

### 2.1 Worked example with real data

This is the scenario the prompt suggests, adapted to the test material that actually exists. I did not have a recording of ami asking nik to wash his car, so I use the real conversation that was actually processed (section 11.3): a 40.30-second file in which three synthetic voices — ami, nik, and a stranger who is never enrolled — speak eight short sentences. The words are a dementia-friendly chat about a visit from ami's daughter.

**What the module receives:** the file `tests/audio_local/convo.wav` (40.30 s, 24 kHz, mono), and the string `captured_at = "2026-12-12T22:21:00"`.

**Step 1 — load.** The file is read into memory as a mono waveform at 16 kHz, and its SHA-256 hash is computed (`e94a529a1020…`). Took 1.9–2.2 s.

**Step 2 — voice activity detection.** The Silero VAD model marks the stretches that contain speech: 29.86 s of speech in this file. Took 0.41–0.47 s. Because there is more than 0.3 s of speech, processing continues.

**Step 3 — diarization.** The pyannote pipeline returns 12 short turns that it groups into **2 speakers**, named `SPEAKER_00` and `SPEAKER_01` by the model. Took 62–69 s. (This is where the module makes its first mistake — see step 6.)

**Step 4 — speech to text.** Whisper small transcribes the whole file into 97 timestamped words, for example `"Your daughter, Myra, is coming to visit on Sunday afternoon."`. Took 17.9–19.7 s.

**Step 5 — voiceprints and matching.** For each detected speaker, every clean segment is turned into a 256-number "voiceprint" and averaged. `SPEAKER_00`'s voiceprint is 0.937 similar to ami's enrolled voiceprint → identified as ami. `SPEAKER_01` scores 0.875 against nik → identified as nik. Took 2.1–4.5 s.

**Step 6 — sentences.** Each Whisper word is given the speaker whose turn covers it, and consecutive words by the same speaker are joined until there is a pause longer than 0.6 s, a full stop, or a change of speaker. Result: 14 sentences.

**What the module returns** (abridged from the real file `tests/outputs_local/convo.json`):

```json
"speakers": [
  {"speaker_key": "SPEAKER_00", "person_id": "p_ami", "name": "ami", "relation": "self",
   "display_label": "ami", "status": "identified", "match_score": 0.9369,
   "best_guess": null, "total_speech_s": 12.774},
  {"speaker_key": "SPEAKER_01", "person_id": "p_nik", "name": "nik",
   "relation": "friend of ami", "display_label": "nik (friend of ami)",
   "status": "identified", "match_score": 0.8753, "best_guess": null,
   "total_speech_s": 14.595}
],
"utterances": [
  {"id": 1, "start": 0.0, "end": 1.46, "speaker_key": "SPEAKER_00", "person_id": "p_ami",
   "display_label": "ami", "text": "Good morning, Nick.", "label_confidence": 0.9369, "overlap": false},
  {"id": 3, "start": 5.68, "end": 7.04, "speaker_key": "SPEAKER_01", "person_id": "p_nik",
   "display_label": "nik (friend of ami)", "text": "That is good to hear.",
   "label_confidence": 0.8753, "overlap": false}
]
```

**The mistake in this example:** the stranger's two sentences ("Excuse me, I am looking for the community center." / "Is it on this street?") are labelled **nik**. The diarizer merged the stranger's voice into `SPEAKER_01`. Out of 14 sentences, 12 are right (85.7 %). This is documented honestly in section 11.3 and in `LOCAL_TTS_E2E_REPORT.md`.

**Step 7 — save.** The same dict is written to a `.json` file (here `tests/outputs_local/convo.json`) and its path is available as `lab.last_json_path`.

---

## 3. Inputs and outputs (the contract)

### 3.1 Inputs

| Input | Type | Where it comes from | Notes |
|---|---|---|---|
| audio file | a path on disk | capture app | any format `soundfile`/libsndfile can read (wav, flac, ogg), otherwise the module shells out to `ffmpeg` (`voice_labeler/audio.py:30-45`). Stereo is mixed down to mono, any sample rate is resampled to 16 kHz |
| `captured_at` | `str` or `None` | capture app / integrator | ISO-8601. It is **stored verbatim** and never parsed, so the module does not care about the timezone — but it does not convert or check it either. `None` is allowed and stored as `null` |
| enrolment clip | a path on disk | family portal / integrator | clean 20–30 s of **one** person; at least 2 s of detected speech or `enroll` raises `ValueError` (`pipeline.py:130-133`) |
| `cancel_event` | `threading.Event` or `None` | integrator | checked *between* stages only |
| `output_path` | path or `None` | integrator | if `None`, the file name is made automatically (section 3.5) |

### 3.2 The transcript object (returned by `process_audio`, saved as `.json`)

Top level:

| Field | Type | Meaning | Can it be null? | Example |
|---|---|---|---|---|
| `module` | string | always `"voice_labeler"` | no | `"voice_labeler"` |
| `version` | string | module version | no | `"0.1"` |
| `source` | object | describes the input file | no | see below |
| `speakers` | list of objects | one entry per **detected voice** in this file | no, can be `[]` | |
| `utterances` | list of objects | one entry per **sentence** | no, can be `[]` | |
| `timings` | object | seconds per stage and the realtime factor | no | |
| `errors` | list of objects | non-fatal stage failures | no, usually `[]` | `[{"stage": "stt", "error": "..."}]` |

`source`:

| Field | Type | Meaning | Null? | Example |
|---|---|---|---|---|
| `audio_path` | string | **absolute** path of the input file (`.resolve()` in `pipeline.py:258`) | no | `"C:\\...\\tests\\audio_local\\convo.wav"` |
| `captured_at` | string or null | what the caller passed in, unchanged | yes | `"2026-12-12T22:21:00"` |
| `duration_s` | number | length of the audio in seconds, 3 decimals | no | `40.3` |
| `sha256` | string | SHA-256 of the file bytes, for deduplication by the caller | no | `"e94a529a1020aea73d15f2e3a9f6311574b8d4e4ec5d86b78b014b10a89d0b14"` |

Each entry of `speakers`:

| Field | Type | Meaning | Allowed values | Null? | Example |
|---|---|---|---|---|---|
| `speaker_key` | string | the diarizer's own label, only meaningful **inside this file** | `SPEAKER_00`, `SPEAKER_01`, … | no | `"SPEAKER_01"` |
| `person_id` | string or null | the stable database id, see 3.6 | `p_ami`, `p_unknown_voice_1`, … | yes (when `uncertain`) | `"p_nik"` |
| `name` | string | person's name, `""` if not known | any | no | `"nik"` |
| `relation` | string | free text, `""` if not known | any | no | `"friend of ami"` |
| `display_label` | string | what a human should read | `"ami"`, `"nik (friend of ami)"`, `"unknown_voice_1"`, `"unknown"` | no | `"nik (friend of ami)"` |
| `status` | string | how sure the matcher is | `identified`, `uncertain`, `unknown` | no | `"identified"` |
| `match_score` | number | cosine similarity to the best known person, 0…1 | | no | `0.8753` |
| `best_guess` | string or null | the candidate name when `uncertain` | | yes | `"ami"` |
| `total_speech_s` | number | seconds of speech this voice produced in this file | | no | `14.595` |

Each entry of `utterances`:

| Field | Type | Meaning | Null? | Example |
|---|---|---|---|---|
| `id` | integer | 1, 2, 3 … in time order, **inside this file** | no | `3` |
| `start` | number | start time in seconds from the beginning of the file | no | `5.68` |
| `end` | number | end time in seconds | no | `7.04` |
| `speaker_key` | string | points into `speakers[]` | no | `"SPEAKER_01"` |
| `person_id` | string or null | copied from the speaker entry | yes | `"p_nik"` |
| `display_label` | string | copied from the speaker entry | no | `"nik (friend of ami)"` |
| `text` | string | the sentence | no | `"That is good to hear."` |
| `label_confidence` | number | the speaker's `match_score` | no | `0.8753` |
| `overlap` | boolean | true if someone else was talking during this sentence | no | `false` |

`timings`:

| Field | Type | Meaning |
|---|---|---|
| `vad_s` | number | seconds spent on voice activity detection |
| `diarization_s` | number | seconds spent on diarization (the expensive one) |
| `stt_s` | number | seconds spent on Whisper |
| `matching_s` | number | seconds spent making voiceprints and matching them |
| `realtime_factor` | number | total wall time ÷ audio duration. 2.0 means "one minute of audio takes two minutes" |

### 3.3 What other modules should do with `status`

| `status` | Meaning | What the caller should do |
|---|---|---|
| `identified` | score ≥ `matching.identified_threshold` **and** at least `matching.min_speech_s` seconds of speech | use `display_label` as a name. Safe to write "ami said …" in a diary |
| `uncertain` | score is in the middle band, **or** too little speech (< 3 s by default) | **do not show the name.** Either say "someone said …" or show `best_guess` only as "possibly ami". `person_id` is `null` on purpose |
| `unknown` | score below the middle band: a voice nobody enrolled | show `display_label`, e.g. `unknown_voice_1`. The family portal can later call `rename_person` to give it a real name |

`overlap: true` means two people spoke at the same time during this sentence; the words belong to the speaker who dominates. A caller that wants to be careful can treat overlapping sentences as low confidence.

### 3.4 Errors

| Situation | What happens | What the caller sees |
|---|---|---|
| file does not exist | `FileNotFoundError` raised before any work (`pipeline.py:172-173`) | exception, no JSON |
| file exists but cannot be decoded | `StageError("load", …)` (`pipeline.py:185-186`) | exception; message `stage 'load' failed: ...` |
| VAD crashes | `StageError("vad", …)` | exception |
| diarization crashes (e.g. model missing, bad token) | `StageError("diarization", …)` | exception |
| Whisper crashes | **not fatal.** Logged, recorded in `errors[]`, `utterances` become `[]` (`pipeline.py:224-229`) | normal JSON with `"errors": [{"stage": "stt", ...}]` and no sentences |
| the sentence-building step crashes | **not fatal**, same treatment (`pipeline.py:246-251`) | JSON with speakers but `"utterances": []` |
| cancelled through `cancel_event` | `CancelledError` raised between stages (`pipeline.py:98-102`) | exception; **no JSON file is written** |
| less than 0.3 s of speech (silence) | early return, **no model is loaded** | JSON with `speakers: []`, `utterances: []`, `realtime_factor` ≈ 0.01 |
| `rename_person`/`delete_person` with a bad id | `KeyError("unknown person_id: ...")` | exception |
| `enroll` with a clip with < 2 s speech | `ValueError` with a hint | exception |
| `enroll` with an empty name | `ValueError("name is required")` | exception |

The CLI prints exceptions as `error: <message>` on stderr and returns exit code `1` (`voice_labeler/cli.py:195-197`); a cancelled run returns `130`.

### 3.5 Time format, timezone and file references

- Every timestamp **inside** the transcript (`start`, `end`, `duration_s`) is a **number of seconds from the start of that audio file**, as a float with 2–3 decimals. There is no absolute clock time anywhere in `utterances`.
- The only absolute time is `source.captured_at`, which is whatever the caller supplied, **copied without conversion**. The module itself never reads the system clock to describe the recording.
- Database timestamps (`created_at`, `updated_at`) are UTC in ISO-8601 with seconds, produced by `utcnow()` in `voice_labeler/db.py:53-54`, for example `2026-12-12T16:39:30+00:00`.
- The automatic output file name uses **local** wall-clock time (`datetime.now()` in `pipeline.py:431`), e.g. `convo_20261212_222846.json`. So the file name is local time and the database is UTC — do not mix them up.
- All paths inside JSON are **absolute** (`audio_path`). Everything else (config values, CLI arguments) may be relative; relative config values are resolved against the folder that holds the config file (`voice_labeler/config.py:116-122`).

### 3.6 How IDs are made

- `person_id` is readable, not random: `p_` + a lower-case slug of the name (`p_ami`, `p_nik`). If that id already exists, `_2`, `_3` … is appended (`voice_labeler/db.py:100-115`).
- Unknown voices get a name first and an id from that name: `unknown_voice_1` → `p_unknown_voice_1` (`voice_labeler/matcher.py:123-126`). The counter lives in the `meta` table under the key `unknown_counter`.
- Renaming a person keeps their `person_id`; only `name` and `relation` change. **Transcripts stay valid.**
- `print_id` for a voiceprint is random: `vp_` + 8 hex characters.
- `speaker_key` is **not** an id. `SPEAKER_00` in one file may be a different person than `SPEAKER_00` in another; only `person_id` is stable.

### 3.7 Other outputs of the module

| Call | Returns |
|---|---|
| `enroll(name, relation, audio_path)` | `{"person_id", "name", "relation", "display_label", "speech_s", "n_voiceprints", "embedding_model", "enroll_s"}` — real output: `{"person_id": "p_ami", "name": "ami", "relation": "self", "display_label": "ami", "speech_s": 16.6, "n_voiceprints": 1, "embedding_model": "pyannote/wespeaker-voxceleb-resnet34-LM", "enroll_s": 23.48}` |
| `rename_person(person_id, name, relation)` | `{"person_id", "name", "relation", "display_label", "was"}` — real output: `{"person_id": "p_unknown_voice_1", "name": "sarah", "relation": "daughter of ami", "display_label": "sarah (daughter of ami)", "was": "unknown_voice_1"}` |
| `delete_person(person_id)` | `{"person_id", "deleted": true, "name"}` — real output: `{"person_id": "p_unknown_voice_1", "deleted": true, "name": "sarah"}` |
| `list_people()` | list of `{"person_id", "name", "relation", "kind", "created_at", "n_voiceprints", "display_label"}` |
| `calibrate()` | `{"people", "voiceprints", "same_speaker": {n,min,median,max}, "different_speaker": {...}, "current_thresholds", "suggested_identified_threshold", maybe "note"}` |
| `render_transcript(json_path)` | the same transcript dict, with names refreshed from the database |

---

## 4. Folder and file map

Everything below is inside `voice-system\`. `[S]` = source code, `[C]` = config, `[T]` = test, `[D]` = development script, `[G]` = generated at run time, `[X]` = excluded (downloaded or generated, not documented line by line).

| Path | What it is |
|---|---|
| `voice_labeler\__init__.py` `[S]` | package marker, re-exports `VoiceLabeler`, `Config`, `CancelledError`, `StageError`, `VERSION` |
| `voice_labeler\__main__.py` `[S]` | 4 lines, lets `python -m voice_labeler` work |
| `voice_labeler\pipeline.py` `[S]` | the orchestrator: `VoiceLabeler` class, stages, sentence building, save/render, people admin, calibrate |
| `voice_labeler\config.py` `[S]` | `Config` class, defaults, dotted access, path resolution |
| `voice_labeler\db.py` `[S]` | SQLite `VoiceStore`, schema, embedding packing, `merge_embeddings` |
| `voice_labeler\audio.py` `[S]` | loading/resampling, SHA-256, Silero VAD, energy VAD fallback |
| `voice_labeler\models.py` `[S]` | `ModelManager`: loads the three models once, reads the HF token |
| `voice_labeler\embeddings.py` `[S]` | `SpeakerEmbedder`: per-speaker averaged voiceprints |
| `voice_labeler\matcher.py` `[S]` | `Matcher`: decision bands, unknown voices, adaptive update |
| `voice_labeler\stt.py` `[S]` | one function: `transcribe()` around faster-whisper |
| `voice_labeler\utterances.py` `[S]` | words → sentences, speaker assignment, overlap flag |
| `voice_labeler\cli.py` `[S]` | argument parsing and the eight subcommands (`enroll`, `process`, `rename`, `delete`, `list-people`, `calibrate`, `render`, `preload`) |
| `config.yaml` `[C]` | the real, calibrated settings (section 5.4) |
| `config_local_test.yaml` `[C]` | same settings, separate database, used for the local-TTS test |
| `config_local_test3.yaml` `[C]` | same, with `min_speakers: 3` / `max_speakers: 3` |
| `requirements.txt` `[C]` | pinned package versions |
| `README.md` | the short user-facing readme |
| `LOCAL_TTS_E2E_REPORT.md` | the report of the end-to-end test with local models |
| `MODULE_DOCS.md`, `MODULE_DOCS_FULL.md`, `module_manifest.json`, `code_walkthrough\` | this documentation |
| `tests\test_unit.py` `[T]` | 14 fast tests, no models |
| `tests\test_integration.py` `[T]` | 5 slow tests with the real models |
| `tests\run_eval.py` `[T]` | the ground-truth evaluation and its metrics |
| `tests\smoke_cli.py` `[T]` | end-to-end CLI test: rename → render → delete → background → cancel |
| `tests\make_test_audio.py` `[T]` | builds the evaluation clips and `ground_truth.json` |
| `tests\make_local_tts_audio.py` `[T]` | builds the local-TTS clips and their `ground_truth.json` |
| `tests\audio\` `[X]` | the generated test clips (`.wav`) and `ground_truth.json` |
| `tests\audio\turns\` `[X]` | the individual dialogue turns used to build the clips |
| `tests\audio_local\` `[G]` | the local-Kokoro clips from 2026-12-12 (`convo.wav`, `enroll_*.wav`, `turn_*.wav`, `tts_smoke.wav`) |
| `tests\eval.db`, `tests\eval.log`, `tests\eval_config.yaml`, `tests\eval_console.log` `[G]` | written by `run_eval.py` |
| `tests\outputs\eval\report.json` `[G]` | the evaluation numbers |
| `tests\outputs\eval\*.json` `[G]` | per-file transcripts from the evaluation |
| `tests\outputs\smoke\` `[G]` | files written by `smoke_cli.py` |
| `tests\outputs_local\` `[G]` | transcripts, logs and `voice_labeler.db` of the local-TTS test, plus `readback.wav` |
| `tests\outputs_local\doc_demo\` `[G]` | the throwaway database used to capture the real rename/delete examples in section 3.7 |
| `scripts\setup_env.ps1` `[D]` | creates the venv and installs packages |
| `scripts\download_models.py` `[D]` | one-time model download + API introspection |
| `scripts\probe_api.py`, `probe_diarization.py`, `probe_turns.py`, `diag_embeddings.py`, `sweep_clustering.py` `[D]` | investigation scripts used while building (they explain the design decisions in section 8) |
| `scripts\show_output.py`, `show_eval.py`, `quick_process.py` `[D]` | small helpers to print results |
| `scripts\tts_local.py` `[D]` | local Kokoro TTS wrapper (test material + read-back) |
| `scripts\download.log`, `download_report.json`, `setup.log` `[G]` | logs from the download and setup runs |
| `voice_labeler.db` `[G]` | the **default** database (created on first run, in `storage.db_path`) |
| `voice_labeler.log` `[G]` | the **default** log file (created on first run, in `logging.file`) |
| `outputs\*.json` `[G]` | transcripts written by earlier runs |
| `.venv\` `[X]` | the virtual environment (not part of the module) |
| `__pycache__\`, `.pytest_cache\` `[X]` | Python caches |

Created automatically at run time: the database file and its folder, the log file, the output folder and the transcript `.json`. Downloaded models live **outside** this folder, in `C:\Users\LENOVO\.cache\huggingface\hub\` (section 5.2).

---

## 5. Setup, configuration and running

### 5.1 Install from a clean machine

1. Install **Python 3.12** (64-bit) for Windows. On this machine it is `C:\Users\LENOVO\AppData\Local\Programs\Python\Python312\python.exe`. Tick "Add python.exe to PATH" if you want the shorter commands.
2. Install **ffmpeg** and make sure `ffmpeg` is on the PATH. It is only used for audio formats libsndfile cannot read (m4a, mp4, opus …). Without it, `.wav`/`.flac`/`.ogg` still work.
3. Create the virtual environment and install the packages. The script `scripts\setup_env.ps1` does steps 3–5, but it **hard-codes the paths of this laptop** (`$root` and `$py` at the top, lines 2–3) — edit them first, or run the commands by hand:

```powershell
cd C:\Users\LENOVO\Desktop\project\manus\voice-system
& "C:\Users\LENOVO\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip setuptools wheel
& ".\.venv\Scripts\python.exe" -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
& ".\.venv\Scripts\python.exe" -m pip install pyannote.audio==4.2.0 faster-whisper==1.2.1 ctranslate2==4.9.2 soundfile==0.14.0 numpy==2.5.5 scipy==1.18.1 PyYAML==6.0.4 psutil==7.2.2 huggingface-hub==2.7.0 hf_xet==1.8.2 pytest==9.0.1
```

The exact versions installed here are in `requirements.txt` and repeated in section 17. `torch` **must** come from the CPU wheel index; the normal index pulls a 2.5 GB CUDA build that is useless on this laptop.

4. Optional, only for the local-TTS test material and the read-back: `& ".\.venv\Scripts\python.exe" -m pip install "kokoro>=0.9.4" "misaki[en]"`. Kokoro also pulls a spaCy model (`en_core_web_sm`) on first use — it did that by itself here.

### 5.2 The models that must be downloaded

All downloads happen automatically on first use and go to the Hugging Face cache `C:\Users\LENOVO\.cache\huggingface\hub\`. Sizes below are measured on disk now (whole repository, all formats, symlinks followed):

| Model | Used for | Source | Size on disk | Licence | If it is missing |
|---|---|---|---|---|---|
| `pyannote/speaker-diarization-community-1` | diarization | Hugging Face, **gated** | 62.6 MB | MIT (model card) | download fails with a 401/403 until the licence is accepted; `StageError("diarization", ...)` |
| `pyannote/wespeaker-voxceleb-resnet34-LM` | speaker voiceprints | Hugging Face, open | 50.8 MB | CC-BY-4.0 (model card) | `models.py:98-105` falls back to `pyannote/embedding`; if that also fails, `RuntimeError("no speaker-embedding model could be loaded")` |
| Whisper **small** via faster-whisper (`Systran/faster-whisper-small`) | speech to text | Hugging Face, open | 927.4 MB (repository with several precisions) | MIT | `WhisperModel("small")` tries to download; offline it raises and is caught as a non-fatal STT error |
| Kokoro-82M (`hexgrad/Kokoro-82M`) | **only** test material and read-back | Hugging Face, open | 627.1 MB | Apache-2.0 | not needed by the module itself |

**Licence step for the gated model (must be done once, by a human, in a browser):**

1. Log in to huggingface.co.
2. Open `https://huggingface.co/pyannote/speaker-diarization-community-1`.
3. Click **"Agree and access repository"** and fill in the short form.
4. Create a **read** access token at `https://huggingface.co/settings/tokens` and put it in an environment variable called `HF_TOKEN` (section 5.3).

Without step 3 the download is refused even with a valid token. This is the single most common setup failure.

### 5.3 Environment variables

| Name | Needed? | What it does | Secret? |
|---|---|---|---|
| `HF_TOKEN` | only for the first download (and for any later re-download) | passed to `Pipeline.from_pretrained(token=...)` and `Model.from_pretrained(token=...)` | **yes** — never write it into a file; set it with `setx HF_TOKEN "hf_..."` or in the session |
| `HUGGING_FACE_HUB_TOKEN` | alternative name | read as a fallback, same meaning (`voice_labeler/models.py:19-24`) | yes |
| `HUGGINGFACE_TOKEN` | alternative name | second fallback, same meaning | yes |
| `VOICE_LABELER_CONFIG` | optional | full path of the config file to use when the code is called without one (`voice_labeler/config.py:78-82`) | no |
| `RUN_SLOW` | only for tests | `RUN_SLOW=1` enables `tests/test_integration.py` | no |

Once the models are cached, the module runs with **no token and no network at all**.

### 5.4 Every setting in `config.yaml`

The code ships defaults in `voice_labeler/config.py:16-65`; `config.yaml` overrides some of them. The values actually used here are the ones in `config.yaml` — but note that **four defaults differ from the shipped file** (issue I-1 in section 15). What each key does, and what happens if you move it:

| Key | Shipped value | Default in code | Effect | Too high | Too low |
|---|---|---|---|---|---|
| `diarization.model` | `pyannote/speaker-diarization-community-1` | same | which diarization pipeline | – | – |
| `diarization.use_exclusive` | `true` | `true` | use the pipeline's "exclusive" output (one speaker per instant) for labelling sentences | – | sentences near a speaker change may be split oddly |
| `diarization.device` | `cpu` | `cpu` | `cuda` would need a GPU build of torch | – | – |
| `diarization.min_speakers` | `null` | `null` | force a minimum speaker count | can create phantom speakers | – |
| `diarization.max_speakers` | `null` | `null` | force a maximum | a third person may be merged away | – |
| `diarization.clustering_threshold` | `null` | `null` | pyannote's VBx threshold; higher = more speakers | over-splitting | under-splitting (two people merged) |
| `diarization.min_duration_off` | `null` | `null` | pyannote segmentation parameter | – | – |
| `diarization.split_single_speaker` | `true` | `true` | if diarization finds exactly one speaker, re-estimate the count from voiceprints | – | the 1-speaker bug is not corrected |
| `diarization.split_similarity_threshold` | `0.30` | `0.30` | two clusters closer than this are the same person | fewer speakers detected | one person split in two |
| `diarization.split_min_turn_s` | `0.8` | `0.8` | turns shorter than this are not used for the estimate | too few turns to estimate | noisy short turns pollute the estimate |
| `diarization.split_min_cluster_speech_s` | `2.0` | `2.0` | a cluster needs this much speech to count | misses quiet people | counts noise |
| `diarization.max_speakers_auto` | `4` | `4` | ceiling for the automatic estimate | slower | – |
| `embedding.model` | `pyannote/wespeaker-voxceleb-resnet34-LM` | same | voiceprint model | – | – |
| `embedding.fallback_model` | `pyannote/embedding` | same | used if the main one cannot load | – | – |
| `embedding.device` | `cpu` | `cpu` | – | – | – |
| `embedding.min_segment_s` | `0.25` | `0.25` | segments shorter than this are skipped when building a voiceprint | fewer usable segments | very short segments give noisy voiceprints |
| `stt.model` | `small` | `small` | faster-whisper model name (`tiny`, `base`, `small`, `medium`, `large-v3` …) | much slower, more RAM | more transcription mistakes |
| `stt.device` | `cpu` | `cpu` | – | – | – |
| `stt.compute_type` | `int8` | `int8` | `float16`/`float32` need more RAM | more RAM, a bit more accurate | – |
| `stt.beam_size` | `5` | `5` | Whisper search width | slower | faster, more errors |
| `stt.language` | `null` | `null` | `null` = auto-detect; set `en` to skip detection | wrong forced language ruins the text | – |
| `stt.word_timestamps` | `true` | `true` | needed for sentence building | – | **breaks** speaker assignment if set to false |
| `stt.vad_filter` | `false` | `false` | Whisper's own VAD; ours already ran | double trimming | – |
| `stt.condition_on_previous_text` | `false` | `false` | keeps segments independent | – | – |
| `stt.download_root` | `null` | `null` | where Whisper is cached | – | – |
| `vad.threshold` | `0.5` | `0.5` | Silero speech probability cut-off | speech missed | noise counted as speech |
| `vad.min_speech_duration_ms` | `250` | `250` | shortest speech blip kept | short "yes" dropped | clicks kept |
| `vad.min_silence_duration_ms` | `500` | `500` | silence needed to end a speech region | regions merged | regions fragmented |
| `vad.max_speech_duration_s` | `20` | `20` | Silero splits longer speech | – | – |
| `vad.speech_pad_ms` | `100` | `100` | padding added around speech | – | word endings clipped |
| `matching.identified_threshold` | **`0.42`** | `0.70` | cosine similarity needed to name someone | fewer names, fewer false names | **more false names** (this is the dangerous direction) |
| `matching.uncertain_threshold` | **`0.30`** | `0.50` | below this the voice is "unknown" | more unknowns | more "uncertain" instead of unknown |
| `matching.min_speech_s` | `3.0` | `3.0` | less speech than this is always `uncertain` | short replies never named | one-word noises can be named |
| `matching.unknown_reuse_threshold` | **`0.45`** | `0.80` | similarity needed to reuse a stored `unknown_voice_N` | strangers merged into one id | every appearance gets a new id |
| `adaptive_voiceprint.enabled` | `false` | `false` | add confident voiceprints over time | a wrong match reinforces itself | – |
| `adaptive_voiceprint.min_score` | `0.90` | `0.90` | required score for an update | – | bad updates |
| `adaptive_voiceprint.max_prints_per_person` | `5` | `5` | cap on stored voiceprints | slow matching (tiny effect) | – |
| `utterances.max_gap_s` | `0.60` | `0.60` | a pause longer than this starts a new sentence | long paragraphs | one sentence split in many |
| `utterances.break_on_sentence_end` | `true` | `true` | also break after `.` `!` `?` when there is a gap > 0.15 s (hard-coded in `utterances.py:81`) | – | fewer, longer sentences |
| `utterances.overlap_min_s` | `0.30` | `0.30` | simultaneous speech longer than this sets `overlap: true` | fewer flags | almost every sentence flagged |
| `storage.db_path` | `voice_labeler.db` | same | database file, relative to the config folder | – | – |
| `storage.output_dir` | `outputs` | same | where automatic transcripts are written | – | – |
| `logging.level` | `INFO` | `INFO` | log verbosity (`DEBUG` shows the VAD fallback reason) | – | – |
| `logging.file` | `voice_labeler.log` | same | log file; an empty value means console only | – | – |

### 5.5 Commands

```powershell
cd C:\Users\LENOVO\Desktop\project\manus\voice-system
$py = ".\.venv\Scripts\python.exe"

# enrol people (one clean 20-30 s clip each)
& $py -m voice_labeler enroll --name ami --relation self --audio clip_ami.wav
& $py -m voice_labeler enroll --name nik --relation "friend of ami" --audio clip_nik.wav

# label a recording (prints the JSON and writes outputs\<name>_<timestamp>.json)
& $py -m voice_labeler process visit.wav --captured-at 2026-12-12T18:30:00

# same, as a detached background job, cancellable by creating a file
& $py -m voice_labeler process visit.wav --background --cancel-file stop.flag --out visit.json

# people management
& $py -m voice_labeler list-people
& $py -m voice_labeler rename p_unknown_voice_1 --name sarah --relation "daughter of ami"
& $py -m voice_labeler delete p_unknown_voice_1 --yes
& $py -m voice_labeler calibrate
& $py -m voice_labeler render outputs\visit_20261212_183000.json
& $py -m voice_labeler preload            # download/load all models and report timings

# a different config file
& $py -m voice_labeler --config config_local_test.yaml process tests\audio_local\convo.wav
```

Tests (section 11), and resetting to a clean state:

```powershell
$env:RUN_SLOW="1"; & $py -m pytest -q tests        # all 19 tests, about 3 minutes
& $py -m pytest -q tests\test_unit.py              # the 14 fast ones, about 1 s
& $py tests\run_eval.py                            # the ground-truth evaluation, several minutes
& $py tests\smoke_cli.py                           # CLI end-to-end checks

# reset: delete the database, the transcripts and the log (models stay cached)
Remove-Item voice_labeler.db, voice_labeler.log -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force outputs, tests\outputs\eval
```

### 5.6 Ports, background processes and open files

- **No ports.** Nothing in the module listens on the network or opens a socket.
- **Background jobs:** `process --background` starts a **detached** copy of `python -m voice_labeler` (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, `cli.py:61-66`) and returns its `pid` immediately. It writes its console output to `<audio name>.background.log` unless `--background-log` is given. It survives the terminal closing. To cancel it, either create the `--cancel-file` (it is checked between stages) or kill the pid.
- **Files kept open:** the SQLite database only for the length of a single query (a new connection per operation, `db.py:88-97`), the log file for the life of the process, and the audio file during loading.
- **Model memory** is held for the life of the process; `ModelManager.release()` (`models.py:145-158`) exists but nothing calls it.

---

## 6. How it works, step by step

The numbered list below is `VoiceLabeler.process_audio` (`voice_labeler/pipeline.py:164-276`) plus the helpers it calls. Times are the ones I measured on 2026-12-12 with the 40.30 s local-TTS file (three runs, section 11.3).

1. **Check the file.** `Path(audio_path)`; if it does not exist, raise `FileNotFoundError` (`pipeline.py:171-173`). *Time: instant. Can go wrong: a wrong path, a file still being copied.*
2. **Load (stage `load`).** SHA-256 of the file, then `audio_mod.load_audio` reads it with `soundfile`, mixes to mono, resamples to 16 kHz with `scipy.signal.resample_poly`, and falls back to `ffmpeg` if libsndfile cannot read it (`audio.py:59-76`, `30-45`). *Measured 1.9–2.2 s. Can go wrong: corrupt file → `StageError("load")`.*
3. **Voice activity detection (stage `vad`).** Silero VAD through `faster_whisper.vad.get_speech_timestamps` with the `vad.*` settings (`audio.py:80-96`). If Silero cannot be imported, an energy-threshold VAD takes over (`audio.py:99-123`). The union of the speech regions is summed. *Measured 0.41–0.47 s. Can go wrong: Silero missing → warning + fallback (worse quality).*
4. **Silence shortcut.** If less than 0.3 s of speech is found, return an empty result immediately: **no model is loaded at all** (`pipeline.py:199-204`). *Measured 0.01 realtime factor on a 4 s silence file.*
5. **Cancel check** before diarization (`pipeline.py:205`).
6. **Diarization (stage `diarization`).** `_diarize` runs the pyannote pipeline on the waveform. If it reports exactly one speaker and `split_single_speaker` is on, `_estimate_speaker_count` clusters the per-turn voiceprints and, if it thinks there are more people, the pipeline is run a second time with `num_speakers=k` (`pipeline.py:317-354`). Both the regular and the "exclusive" turn lists are kept. *Measured 62–72 s (≈70 % of the run). Can go wrong: model not downloaded → `StageError("diarization")`; two people merged into one (this actually happened, section 11.3).*
7. **Cancel check** before STT.
8. **Speech to text (stage `stt`).** `transcribe()` (`stt.py:11-36`) runs faster-whisper with word timestamps and returns a list of `{start, end, word}` plus the full text and the detected language. A crash here is **caught** and recorded in `errors[]`; the run continues so the speaker information is not lost (`pipeline.py:222-231`). *Measured 17.9–19.7 s for 97 words.*
9. **Cancel check** before matching.
10. **Voiceprints and matching (stage `matching`).** `_match_speakers` (`pipeline.py:278-314`) groups the regular turns by speaker; for each speaker it keeps only the parts the VAD agrees with, builds a duration-weighted voiceprint from the clean (non-overlapping) segments (`embeddings.py:45-77`), and asks the `Matcher` to name it (`matcher.py:62-129`). *Measured 2.1–4.5 s.*
11. **Cancel check** before the sentence step.
12. **Sentences.** `build_utterances` (`utterances.py:53-115`) gives each word the exclusive speaker active at its midpoint, groups consecutive words by the same speaker, and flags overlap. A crash here is non-fatal. *Measured well under 0.1 s.*
13. **Assemble the result dict** with `timings` and `realtime_factor = total wall time / audio duration` (`pipeline.py:253-270`).
14. **Save.** `_save` writes the JSON to `output_path`, or to `<output_dir>\<audio name>_<YYYYmmdd_HHMMSS>.json` (`pipeline.py:426-438`).

### 6.1 Special paths

| Situation | What happens |
|---|---|
| **uncertain** | the speaker entry has `status: "uncertain"`, `person_id: null`, empty `name`, and `best_guess` filled with the candidate's display label. The sentences still exist and carry the text, but with `display_label: "unknown"` |
| **unknown voice** | a new `persons` row of kind `unknown` with name `unknown_voice_N` is created and the voiceprint is stored; the sentences get `display_label: "unknown_voice_N"` |
| **empty input / silence** | step 4 above; empty `speakers` and `utterances` |
| **huge input** | nothing is chunked. A one-hour file would be diarized and transcribed in one go, using the same ~2.3 GB of RAM but taking hours on this CPU (**NOT RUN** — I did not process anything longer than 40 s) |
| **cancelled job** | `CancelledError` between stages; the CLI prints `cancelled: ...` and returns 130; **no partial JSON is written** because `_save` is only reached at the end |
| **crash inside a stage** | `StageError("<stage>", cause)` names the stage; the CLI prints `error: stage 'x' failed: ...` and returns 1 |
| **STT or sentence step crashes** | recorded in `errors[]`, the rest of the transcript is still produced |

---

## 7. Data storage

One SQLite file (default `voice_labeler.db`) with three tables, created automatically by `VoiceStore.__init__` (`voice_labeler/db.py:80-86`) from the `SCHEMA` string at `db.py:25-50`.

### 7.1 `persons`

| Column | Type | Notes |
|---|---|---|
| `person_id` | TEXT PRIMARY KEY | `p_ami`, `p_nik`, `p_unknown_voice_1` |
| `name` | TEXT NOT NULL DEFAULT '' | for unknown voices: `unknown_voice_1` |
| `relation` | TEXT NOT NULL DEFAULT '' | `self`, `friend of ami`, … |
| `kind` | TEXT, `CHECK (kind IN ('known','unknown'))` | `rename_person` flips `unknown` → `known` |
| `created_at`, `updated_at` | TEXT NOT NULL | UTC ISO-8601 |

Holds one row per known person and per persistent unknown voice. **Who else may read it:** any module may read `person_id` + `name` + `relation` (read-only) to show names; only this module should write it.

### 7.2 `voiceprints`

| Column | Type | Notes |
|---|---|---|
| `print_id` | TEXT PRIMARY KEY | `vp_` + 8 hex chars |
| `person_id` | TEXT NOT NULL REFERENCES persons(person_id) **ON DELETE CASCADE** | |
| `embedding` | BLOB NOT NULL | float32, **L2-normalised before storing**, 256 values × 4 bytes = 1024 bytes |
| `dim` | INTEGER NOT NULL | 256 with the WeSpeaker model |
| `source` | TEXT NOT NULL DEFAULT '' | the enrolment file path, or the literal `"process"` / `"adaptive"` |
| `quality` | REAL | for enrolment: seconds of speech; for adaptive prints: the match score |
| `created_at` | TEXT NOT NULL | UTC |

Index `idx_voiceprints_person` on `person_id`. Several prints per person are allowed; the matcher compares against the **centroid** (mean of the person's prints, re-normalised).

### 7.3 `meta`

| Column | Type | Notes |
|---|---|---|
| `key` | TEXT PRIMARY KEY | only `unknown_counter` is used today |
| `value` | TEXT NOT NULL | the last `unknown_voice_N` number handed out |

### 7.4 Files the module writes

| File | Content | Kept how long |
|---|---|---|
| the database | people, voiceprints, counter | until deleted by the user or by `delete` |
| the log file | one line per stage, per speaker decision | grows slowly; never rotated automatically |
| transcript `.json` | the contract object | until deleted by the user |

### 7.5 Privacy: what deletion does

`delete_person(person_id)` (`db.py:151-166`) deletes **all** rows in `voiceprints` for that person and the row in `persons`, then runs `VACUUM` so the freed pages are actually scrubbed from the file rather than left as recoverable bytes. `VoiceLabeler.delete_person` also logs it.

What deletion does **not** do:

- It does **not** touch the transcripts already written. A transcript that mentions the person keeps `person_id` and `display_label` in the JSON forever unless the caller deletes those files. `render_transcript` will show `"deleted person"` for that id, which is the only hint.
- It does **not** touch the log file, which contains names (`renamed p_x -> sarah`).
- It does **not** delete the enrolment audio file, because the module never copied it — it only stored the path in `voiceprints.source`.
- The audio files themselves are never stored, modified or deleted by this module.

What can never be deleted through this module: the log file, the transcripts, and the enrolment clips. **The integrator must handle those** (section 13.8).

### 7.6 Retention

Nothing expires automatically. Every unknown voice keeps its row and voiceprint forever, which is intended (so the same stranger keeps the same id) but grows without limit if many strangers pass through.

---

## 8. Models and algorithms

### 8.1 Voice activity detection — Silero VAD

- **What it does here:** decides which parts of the file contain speech, so that silence is not sent to the diarizer and enrolment clips can be trimmed.
- **Why this one:** it ships *inside* `faster-whisper` as an ONNX model, so it needs no extra download, no torch graph and is fast on CPU (0.4 s for 40 s of audio).
- **Input/output:** 16 kHz mono float32 waveform in; a list of `{start, end}` seconds out.
- **Speed / RAM:** 0.41–0.47 s for 40.3 s of audio; a few tens of MB.
- **Licence:** MIT.
- **Weaknesses:** it is a speech/non-speech detector, not a noise classifier; in the 10 dB SNR noise clip it still found the speech, but very quiet speech may be missed. If the import fails, an energy VAD takes over whose fixed thresholds (`floor + 8 dB`, at least −55 dB, `audio.py:107-108`) are much cruder.
- **Threshold:** `vad.threshold = 0.5` — the standard Silero default, not tuned here.

### 8.2 Diarization — `pyannote/speaker-diarization-community-1`

- **What it does here:** splits the file into speaker turns and gives each a label `SPEAKER_00`, `SPEAKER_01` …
- **Why this one:** the project spec named it; it is the current open pyannote pipeline and, unlike older ones, it exposes an **exclusive** diarization (each instant belongs to exactly one speaker), which is what sentence labelling needs.
- **Alternatives considered:** none were run head-to-head. What *was* tested is its own `clustering.threshold`: a sweep over 0.6 / 0.7 / 0.8 / 0.9 / 1.0 (`scripts/sweep_clustering.py`) showed no setting that separated two speakers on the short clip, so the default was kept and a separate speaker-count correction was written instead.
- **Input/output:** 16 kHz waveform in; annotation of turns out; 12 turns / 2 speakers on the 40 s file.
- **Speed / RAM:** 62–72 s for 40 s of audio; the pipeline plus its internal embedding model is the bulk of the 2.26 GB peak.
- **Licence:** MIT, but the repository is **gated** — the user must accept the terms once.
- **Known weaknesses (measured):** under-counts speakers on short clips (1 speaker reported for a 2-person clip, which is why `split_single_speaker` exists); it merged a third voice into an enrolled speaker on the 40 s file; it cuts inside long sentences at pauses (12 turns for 8 sentences).

### 8.3 Speaker embeddings — `pyannote/wespeaker-voxceleb-resnet34-LM`

- **What it does here:** turns a stretch of speech into a 256-number vector that represents the voice. Same person → vectors point in almost the same direction; different people → different directions.
- **Why this one:** it is the embedding model that ships with the community-1 pipeline family, so the diarizer and the matcher agree on what a voice looks like. The alternative, `pyannote/embedding`, is older and kept as a configured fallback (`embedding.fallback_model`).
- **Input/output:** a waveform crop in; a 256-float vector out, with a norm around 2.4, which the code normalises.
- **Speed / RAM:** loading 0.7–1.3 s; embedding all clean segments of a 40 s file takes part of the 2.1–4.5 s matching stage; ~50 MB on disk.
- **Licence:** CC-BY-4.0 (model card).
- **Measured separability on this laptop:** same-speaker clips score 0.57–0.60, different speakers 0.01–0.27 for the older synthetic voices (the calibration that set the thresholds). The local-Kokoro ami/nik pair scored **0.003** (real `calibrate` run, section 11.5). But the unenrolled `bm_george` voice scored **0.581** against nik — inside the "same speaker" range of the older voices. That is why a stranger can be named.
- **Weaknesses:** short segments give noisy vectors (hence `embedding.min_segment_s`); background noise shifts them; the score is not calibrated across voices.

### 8.4 Speech to text — Whisper small via faster-whisper

- **What it does here:** words + timestamps.
- **Why this one:** faster-whisper (CTranslate2) is 2–4× faster than openai-whisper on CPU with int8 and needs no torch graph at run time; "small" is the largest model that fits comfortably in the RAM and time budget on this laptop.
- **Input/output:** 16 kHz waveform in; 97 words with start/end times, the text, and the language (`en`, auto-detected).
- **Speed / RAM:** loading 2.1–2.9 s; 17.9–19.7 s for 40 s of audio; roughly 0.9 GB of model files on disk, a few hundred MB of RAM.
- **Licence:** MIT.
- **Weaknesses:** it guesses spellings of names ("Nick" for "Nik", "Myra" for "Mira"); it does not separate overlapping speakers; it can hallucinate on silence (not observed here because the VAD runs first and silence is skipped entirely).

### 8.5 The matching maths, in plain words

Each voiceprint is a list of 256 numbers, scaled so its length is 1. To compare two voices you multiply them element by element and add up the results — this is the **dot product**, and for normalised vectors it equals the **cosine similarity**: 1.0 means "identical direction", 0.0 means "unrelated".

A tiny example with 2 numbers instead of 256: ami's enrolled voice is `(1.0, 0.0)`. A new segment gives `(0.99, 0.14)` (also length 1). The dot product is `1.0×0.99 + 0.0×0.14 = 0.99` → almost certainly ami. Another segment gives `(0.0, 1.0)` → dot product `0.0` → a different voice entirely.

The **centroid** of a person is the average of all their stored voiceprints, re-normalised to length 1, so a person enrolled twice is compared as one voice.

Duration-weighted averaging (`db.merge_embeddings`, `db.py:262-271`): each segment's voiceprint is multiplied by its length in seconds before averaging, so a 6-second segment counts twice as much as a 3-second one. Long segments are more reliable.

### 8.6 Every threshold and where its value came from

| Threshold | Value | How it was chosen |
|---|---|---|
| `matching.identified_threshold` | 0.42 | from `calibrate` on the synthetic test voices: same-speaker 0.57–0.60, different-speaker ≤ 0.27; 0.42 sits between them. **The local-Kokoro test shows this is too low for some voice pairs** (a stranger scored 0.581) |
| `matching.uncertain_threshold` | 0.30 | just above the 0.27 different-speaker maximum, to give a small "uncertain" band |
| `matching.min_speech_s` | 3.0 | a judgement call, not measured: below ~3 s the voiceprint of a sentence is unstable |
| `matching.unknown_reuse_threshold` | 0.45 | must be above the identified threshold, otherwise a stranger could be merged with a stored stranger of another voice; set by hand |
| `adaptive_voiceprint.min_score` | 0.90 | well above the identified threshold, so only very sure matches train the voiceprint |
| `diarization.split_similarity_threshold` | 0.30 | from `scripts/probe_turns.py`: on the two-speaker clip, same-speaker turns scored ≥ 0.57 and different-speaker turns ≤ 0.27, so 0.30 separates them |
| `diarization.split_min_turn_s` | 0.8 | turns shorter than this gave unreliable voiceprints in the probes |
| `diarization.split_min_cluster_speech_s` | 2.0 | a person must speak at least this much to count as present |
| `diarization.max_speakers_auto` | 4 | a memory-aid conversation rarely has more; keeps the estimate from exploding |
| `utterances.max_gap_s` | 0.60 | dialogue turns in the test material are separated by 0.6–0.8 s; smaller values split single sentences |
| `utterances.overlap_min_s` | 0.30 | below this the "overlap" is usually just the diarizer's timing jitter |
| `vad.*` | Silero defaults | not tuned |
| `stt.beam_size` | 5 | Whisper's default |

### 8.7 The speaker-count correction (`_estimate_speaker_count`)

Problem: community-1 reported **one** speaker for a clip with two people. Fix, in `pipeline.py:356-400`: take every turn longer than 0.8 s, compute its voiceprint, cluster the voiceprints with **average-linkage hierarchical clustering** on cosine distance, cut the tree at distance `1 − 0.30` (i.e. similarity 0.30), throw away clusters with less than 2 s of speech, and finally refuse to accept two clusters whose centroids are more than 0.30 similar (that would be one person split by prosody). If the answer is more than 1, re-run the diarizer with `num_speakers=k`.

Measured effect: on the two-speaker turns clip, labels went from **55 % to 92 %** correct (section 11.4). It only triggers when the diarizer reports exactly one speaker — it cannot turn 2 into 3, which is exactly the failure seen on the local-TTS file.

---

## 9. Line-by-line code walkthrough

The full walkthrough is too long to keep in this file (the module plus tests plus scripts is 2 703 non-blank lines, 3 192 including blank lines, across 29 files), so each source file has its own document in `code_walkthrough\`. They are written in the same style: the file's purpose and imports, then the code in chunks of roughly 5–15 lines with line numbers, then the explanation of what each statement does, then the functions' parameters, returns, side effects and exceptions. The line count in a walkthrough's title is taken from the file on disk and may differ by one or two from another file's count depending on whether a trailing newline or blank lines are counted; the authoritative figure for the whole set is the one in the sentence above, measured with `Get-Content <file> | Where-Object { $_.Trim() -ne "" }`.

| File | Walkthrough |
|---|---|
| `voice_labeler/__init__.py` | [code_walkthrough/01_init.md](code_walkthrough/01_init.md) |
| `voice_labeler/__main__.py` | [code_walkthrough/02_main.md](code_walkthrough/02_main.md) |
| `voice_labeler/config.py` | [code_walkthrough/03_config.md](code_walkthrough/03_config.md) |
| `voice_labeler/db.py` | [code_walkthrough/04_db.md](code_walkthrough/04_db.md) |
| `voice_labeler/audio.py` | [code_walkthrough/05_audio.md](code_walkthrough/05_audio.md) |
| `voice_labeler/models.py` | [code_walkthrough/06_models.md](code_walkthrough/06_models.md) |
| `voice_labeler/embeddings.py` | [code_walkthrough/07_embeddings.md](code_walkthrough/07_embeddings.md) |
| `voice_labeler/matcher.py` | [code_walkthrough/08_matcher.md](code_walkthrough/08_matcher.md) |
| `voice_labeler/stt.py` | [code_walkthrough/09_stt.md](code_walkthrough/09_stt.md) |
| `voice_labeler/utterances.py` | [code_walkthrough/10_utterances.md](code_walkthrough/10_utterances.md) |
| `voice_labeler/pipeline.py` | [code_walkthrough/11_pipeline.md](code_walkthrough/11_pipeline.md) |
| `voice_labeler/cli.py` | [code_walkthrough/12_cli.md](code_walkthrough/12_cli.md) |
| `tests/test_unit.py` | [code_walkthrough/13_test_unit.md](code_walkthrough/13_test_unit.md) |
| `tests/test_integration.py` | [code_walkthrough/14_test_integration.md](code_walkthrough/14_test_integration.md) |
| `tests/run_eval.py` | [code_walkthrough/15_run_eval.md](code_walkthrough/15_run_eval.md) |
| `tests/smoke_cli.py` | [code_walkthrough/16_smoke_cli.md](code_walkthrough/16_smoke_cli.md) |
| `tests/make_test_audio.py` | [code_walkthrough/17_make_test_audio.md](code_walkthrough/17_make_test_audio.md) |
| `tests/make_local_tts_audio.py` | [code_walkthrough/18_make_local_tts_audio.md](code_walkthrough/18_make_local_tts_audio.md) |
| `scripts/setup_env.ps1` | [code_walkthrough/19_setup_env.md](code_walkthrough/19_setup_env.md) |
| `scripts/download_models.py` | [code_walkthrough/20_download_models.md](code_walkthrough/20_download_models.md) |
| `scripts/tts_local.py` | [code_walkthrough/21_tts_local.md](code_walkthrough/21_tts_local.md) |
| `scripts/probe_api.py` | [code_walkthrough/22_probe_api.md](code_walkthrough/22_probe_api.md) |
| `scripts/probe_diarization.py` | [code_walkthrough/23_probe_diarization.md](code_walkthrough/23_probe_diarization.md) |
| `scripts/probe_turns.py` | [code_walkthrough/24_probe_turns.md](code_walkthrough/24_probe_turns.md) |
| `scripts/diag_embeddings.py` | [code_walkthrough/25_diag_embeddings.md](code_walkthrough/25_diag_embeddings.md) |
| `scripts/sweep_clustering.py` | [code_walkthrough/26_sweep_clustering.md](code_walkthrough/26_sweep_clustering.md) |
| `scripts/show_output.py` | [code_walkthrough/27_show_output.md](code_walkthrough/27_show_output.md) |
| `scripts/show_eval.py` | [code_walkthrough/28_show_eval.md](code_walkthrough/28_show_eval.md) |
| `scripts/quick_process.py` | [code_walkthrough/29_quick_process.md](code_walkthrough/29_quick_process.md) |

**Excluded from the walkthrough** (downloaded or generated, not written by hand): everything under `.venv\`, `__pycache__\`, `.pytest_cache\`, `tests\audio\`, `tests\audio_local\`, `tests\outputs*\`, `tests\eval.db`, all `*.log` files, `scripts\download_report.json`, `voice_labeler.db`, `outputs\*.json`, and the three `config*.yaml` files (documented key by key in section 5.4 instead).

---

## 10. Design decisions and trade-offs

| Decision | Alternative | Why |
|---|---|---|
| **An uncertain voice never gets a name** (`person_id: null`, empty `name`, only `best_guess`) | name the best candidate and mark it as low confidence | in a memory aid for someone with dementia, a wrong name is worse than no name: it can make the patient believe a stranger is their daughter |
| **Unknown voices get a permanent id** (`unknown_voice_N`, stored in the database) | always call every stranger "unknown" | so the family can later say "this is sarah" once and every transcript can be relabelled at read time |
| **Labels are resolved at read time** (`render_transcript`) | rewrite every stored transcript when a person is renamed | transcripts are plain files that other modules already copied; re-resolving from `person_id` means a rename fixes the past too |
| **Several voiceprints per person, matched against the centroid** | store exactly one enrolment print | allows future extra clips and adaptive updates without a schema change |
| **Diarization first, STT on the whole file** | transcribe first, then assign speakers | Whisper's own timestamps are word-level and reliable; running it once on the whole file is much faster than per segment |
| **Exclusive diarization for labelling, regular for overlap** | regular for both | with exclusive output every instant has exactly one speaker, so sentence building cannot produce gaps; the regular output still shows simultaneous speakers, which is what the `overlap` flag needs |
| **A speaker-count correction only when the diarizer says "1 speaker"** | always estimate the count ourselves | estimating from voiceprints is cruder than pyannote's own clustering; it is only worth it where pyannote is clearly wrong. Trade-off: it cannot fix a 2→3 merge (this is a real limitation, section 11.3) |
| **STT failure is not fatal** | abort the file | the speaker information is valuable on its own ("someone was here at 18:30") |
| **No chunking of long files** | split into 5-minute chunks | simpler, and the expected recordings are short visits; the cost is that a very long file is slow and a diarization mistake affects the whole file (**NOT RUN** beyond 40 s) |
| **SQLite with one connection per operation** | one long-lived connection, or Postgres | no server to install, no port, safe when several threads/processes touch it (30 s busy timeout) |
| **Models loaded once per process** | reload per call | loading the diarizer takes ~20 s; this is the difference between 92 s and 110 s per file |
| **`enroll` gives `relation="self"` when the name is "ami"** | require the relation | a hard-coded shortcut for the user's own name — see issue I-2 |
| **Paths in config are relative to the config file** | relative to the working directory | the module can then be started from anywhere |

---

## 11. Testing and measured results

Everything in this section was run on this laptop on 2026-12-12, CPU only. The test audio is **synthetic** — there are no human recordings on this machine. Two sources: earlier clips made with a cloud TTS (`tests/audio/`), and local-Kokoro clips (`tests/audio_local/`). Both are described below.

### 11.1 Unit tests — `tests/test_unit.py`

What they check: config defaults and dotted access, path resolution, readable unique `person_id`s, voiceprint storage and centroid, deletion, display-label rules, the three matching bands, the short-speech rule, persistent unknown voices, adaptive updates, `speaker_at` with gaps, sentence grouping and overlap flagging, and relabelling an old transcript after a rename. **No model is loaded.**

How to run: `& $py -m pytest -q tests\test_unit.py`

**Result now: 14 passed, about 1 s** (measured as part of the full run: 19 passed in 171.20 s, of which 14 are these).

### 11.2 Integration tests — `tests/test_integration.py`

What they check, with the **real models**: a silence file costs almost nothing (no diarization at all, RTF < 0.2); two enrolled speakers are both `identified`; a stranger becomes an `unknown_voice_*`; the output contains every contract field; a pre-set cancel event raises `CancelledError`.

How to run: `$env:RUN_SLOW="1"; & $py -m pytest -q tests\test_integration.py`

**Result now: 5 passed** (part of the same 19 passed / 171.20 s run). An earlier attempt was reported as "exit 137"; that was the run being interrupted by the user's next message, not a crash — the clean re-run passed.

### 11.3 End-to-end run with local models (Kokoro → diarization → STT → Kokoro)

Full report: `LOCAL_TTS_E2E_REPORT.md`. Audio: `tests/audio_local/convo.wav`, 40.30 s, 8 turns, three distinct Kokoro voices, one of them never enrolled. Ground truth: exact sentence offsets from the generator, `tests/audio_local/ground_truth.json`.

| Run | Speakers detected | Correct sentences | RTF | Peak RAM |
|---|---|---|---|---|
| auto speaker count, run 1 | 2 (`SPEAKER_00` = ami 0.937, `SPEAKER_01` = nik 0.875) | 12 / 14 = 85.7 % | 2.31 | – |
| auto speaker count, run 2 | identical | 12 / 14 | 2.29 | – |
| auto speaker count, run 3 (psutil) | identical | 12 / 14 | 2.10 | 2263 MB |
| speaker count forced to 3 | 3 (`SPEAKER_02` also matched **nik**, 0.581) | 12 / 14 | 2.42 | – |

Turn boundaries: every one of the 8 turns was found; speaker changes detected within **±0.16 s** of the true start; sentence ends come **0.5–0.8 s early** (the transcript stops at the last Whisper word, not at the end of speech). Diarization produced 12 turns for 8 sentences because it cuts at internal pauses.

The mistake: the unenrolled stranger was merged into nik's cluster (auto) and named nik (forced). Of the 3 sentences the stranger spoke, 2 were wrongly named in the auto run.

### 11.4 Ground-truth evaluation — `tests/run_eval.py`

What it checks: six clips with exact offsets, each processed through the real pipeline; accuracy, how often a stranger was given a known name, realtime factor, peak RAM (sampled by a thread every 0.1 s including child processes).

How to run: `& $py tests\run_eval.py`. Full numbers in `tests\outputs\eval\report.json`.

**Result measured earlier today in this session** (not re-run while writing this document — re-running takes several minutes and does not change the code):

| Clip | What it tests | Result |
|---|---|---|
| `turns_test.wav` (22.8 s) | two enrolled speakers in turns | 11/12 labels correct (92 %), both identified (0.71 / 0.72), RTF 2.4, peak RAM 2.6 GB |
| `short_test.wav` (6.8 s) | sub-1 s utterances | one merged 5.3 s utterance, `uncertain` (correct by the 3 s rule), RTF 1.3 |
| `stranger_test.wav` (19.8 s) | ami + stranger + nik | 6/8 (75 %), stranger = `unknown_voice_1` |
| `overlap_test.wav` (22.8 s) | stranger talking over both | 9/14 (64 %), 7 sentences flagged `overlap` |
| `noisy_test.wav` (22.8 s, 10 dB SNR) | white noise | 11/12 (92 %) |
| `silence_test.wav` (4 s) | silence | 0 speakers, RTF 0.01, no model loaded |
| **total** | | **37/46 = 80.4 %**, 4 of 8 stranger sentences wrongly named (all inside the overlap clip), 9 `uncertain`, mean RTF 1.85, peak RAM 2.6 GB |

### 11.5 CLI smoke test — `tests/smoke_cli.py`

What it checks, through the real command line: `list-people`, `calibrate`, `process` on a stranger clip → unknown voice, `rename` → `render` shows the new name in the old transcript, `delete` → gone from `list-people`, `--background` writes its JSON, and a pre-created cancel flag makes the run exit 130 **without writing a JSON**.

How to run: `& $py tests\smoke_cli.py` (needs `voice_labeler.db` with ami and nik enrolled).

**Result measured earlier today: 10/10 checks passed** (it found and confirmed two real bugs before that, section 17.3). **NOT RUN while writing this document.**

### 11.6 `calibrate` — measured now

```
{
  "people": 2, "voiceprints": 2,
  "same_speaker": {"n": 0},
  "different_speaker": {"n": 1, "min": 0.003, "median": 0.003, "max": 0.003},
  "current_thresholds": {"identified": 0.42, "uncertain": 0.3},
  "suggested_identified_threshold": null,
  "note": "enroll at least two clips of the same person to measure same-speaker similarity"
}
```

With one voiceprint per person, no same-speaker pair exists, so only the different-speaker distance (0.003, ami vs nik) is measured. To get a suggestion, enrol a person twice.

### 11.7 What was never tested

- Real human recordings, real rooms, echo, a moving phone, accents, elderly speech. **NOT RUN** (no such material exists here).
- Files longer than 40 s. **NOT RUN.**
- Languages other than English. **NOT RUN** (Whisper auto-detects, but nothing else was tested).
- More than 3 speakers in one file. **NOT RUN.**
- The energy-VAD fallback path (Silero is installed, so it never triggered). **NOT RUN.**
- Concurrent processes writing the database at the same time (two background jobs). **NOT RUN.**
- `ModelManager.release()`. **NOT RUN** (nothing calls it).
- The `preload` command through the CLI (the API `preload()` was used by `run_eval.py`). **NOT RUN.**

---

## 12. Failure guide

| Symptom the user sees | Most likely cause | Where to look | How to confirm | How to fix |
|---|---|---|---|---|
| `error: stage 'diarization' failed: ...401...` or `...403...` | HF token missing/expired, or the model licence not accepted | `voice_labeler/models.py:50-84` | run `python -m voice_labeler preload` and read the error | set `HF_TOKEN`; accept the licence on the model page (section 5.2) |
| `error: stage 'diarization' failed: ...LocalEntryNotFoundError` / offline error | models not downloaded yet and no network | `models.py:56-62` | look in `C:\Users\LENOVO\.cache\huggingface\hub\` | connect once, run `preload` |
| `error: stage 'load' failed: ...` | wrong path, corrupt or unsupported audio | `voice_labeler/audio.py:59-76` | open the file in any player | convert to `.wav` 16 kHz mono; install ffmpeg |
| `error: audio file not found: ...` | wrong path, or a relative path from a different working directory | `pipeline.py:171-173` | `Test-Path` the path | pass an absolute path |
| `utterances: []` but `speakers` filled, `errors` mentions `stt` | Whisper crashed (out of memory, missing model) | `pipeline.py:222-231`, `stt.py:11-36` | read `errors[0].error` | free RAM; set `stt.model: base` |
| `utterances: []` and `speakers: []`, duration normal | the file has less than 0.3 s of speech, or the VAD threshold is too high | `pipeline.py:199-204`, `audio.py:80-96` | check `timings.diarization_s == 0` | lower `vad.threshold` |
| A person is named wrongly | threshold too low for this voice pair, or the diarizer merged two people | `matcher.py:92-101`, `pipeline.py:317-354` | run `calibrate`; look at `match_score` in the JSON | raise `matching.identified_threshold`; use `min_speakers`/`max_speakers` |
| A stranger is called "unknown" repeatedly with different ids | `unknown_reuse_threshold` too high | `matcher.py:108-121` | compare the ids across files | lower `matching.unknown_reuse_threshold` |
| Processing is very slow | diarization on CPU is the bottleneck; or a long file | `pipeline.py:207-218` | read `timings.diarization_s` | smaller `stt.model` does not help diarization; run as a background job; shorter recordings |
| Out of memory / machine freezes | diarizer + Whisper + torch in one process (~2.3 GB measured, more on a long file) | `models.py` | watch Task Manager | close other programs; smaller Whisper; process shorter files |
| `sqlite3.OperationalError: database is locked` | another process holds a write lock longer than 30 s | `db.py:88-97` | check for a stuck background job | wait; kill the stuck job; never copy the db file while running |
| Two runs write the same output file | same audio file processed twice within the same second | `pipeline.py:426-438` | compare the names | pass an explicit `--out` |
| `error: unknown person_id: p_...` | wrong id, or the person was deleted, or a different database is being used | `pipeline.py:475-478` | `list-people` | use an id from `list-people`; check `--config` |
| `cannot open log file` warning | `logging.file` points into a folder that does not exist | `pipeline.py:72-79` | read the warning | create the folder |
| Background job never finishes | it is still diarizing (≈1–3× realtime) or it is stuck on a download | the `.background.log` file next to the audio | read the log | wait; create the `--cancel-file` |
| Cancelled run leaves no JSON | **by design** — cancellation is checked between stages and saving happens last | `pipeline.py:98-102` | look for `cancelled:` in the console | re-run if needed |
| Version mismatch (`numpy`/`scipy`/`pyannote` errors) | packages installed without the pinned versions | `requirements.txt` | `pip list` | reinstall with the pins in section 17 |
| Timezone confusion in the family portal | transcript `captured_at` is copied as given; db times are UTC; file names are local time | `pipeline.py:259`, `db.py:53-54`, `pipeline.py:431` | compare the three | always pass `captured_at` in UTC and store it as given |
| `stage 'matching' failed: no speaker-embedding model could be loaded` | both embedding models missing and no network | `models.py:87-116` | `preload` | download once with a token |

Symptoms I actually hit while building: the licence refusal (403) before the token was accepted; the "1 speaker for 2 people" bug that led to `split_single_speaker`; the CLI ignoring `--out` (fixed); `render` reading the transcript path as a config path (fixed); `Config.save()` failing on a non-existent folder (issue I-6); and a `KeyError: 'start_s'` while reading a transcript because the fields are `start`/`end`, not `start_s`/`end_s`.

---

## 13. Integration guide

### 13.1 How to call it

**As a Python import** (the normal way, same process, models stay loaded):

```python
from voice_labeler import VoiceLabeler, CancelledError, StageError

lab = VoiceLabeler()                     # reads config.yaml next to the package
lab.preload()                            # optional: load the models now (about 25 s)
lab.enroll("ami", "self", r"C:\clips\ami.wav")
result = lab.process_audio(r"C:\audio\visit.wav", captured_at="2026-12-12T18:30:00")
print(result["utterances"][0]["display_label"], result["utterances"][0]["text"])
```

**From another process** (a separate worker, so a crash cannot take the main app down):

```powershell
& ".\.venv\Scripts\python.exe" -m voice_labeler --config C:\...\config.yaml process C:\audio\visit.wav --captured-at 2026-12-12T18:30:00 --out C:\out\visit.json
```

then read the JSON file. The CLI prints the same JSON on stdout and writes `error: ...` on stderr with exit code 1, `cancelled: ...` with exit code 130.

**There is no HTTP interface.** Nothing listens on a port. If the integrator wants HTTP, a thin wrapper must be written — this module will not do it (see question Q-4).

### 13.2 What this module expects from others, and promises back

Expects: one audio file per conversation on local disk, a timestamp string, and — for enrolment — a clean clip of one person, 20–30 s.

Promises: a JSON file per conversation with the fields in section 3; `person_id`s that stay stable across files; sentences with `start`/`end` in seconds; `status` that is never `identified` for a voice it is not sure about; and no network access after the models are cached.

### 13.3 Shared conventions that must match across modules

| Convention | This module's rule | What must match |
|---|---|---|
| `person_id` | `p_<slug>`, e.g. `p_ami`, `p_unknown_voice_1` | the **same id must be used by `face_identifier` and the family portal**, otherwise "ami" by voice and "ami" by face are two people |
| timestamps | transcript times are seconds from the start of the file; db times are UTC ISO-8601 | the integrator must store `captured_at` in UTC and keep the audio file path so times can be turned into wall-clock times |
| file paths | absolute paths inside JSON | other modules should copy or move the audio only after the transcript exists |
| language | English only, tested | – |
| units | seconds (floats), similarity 0…1 | – |

### 13.4 Resource budget

| Measure | Value | Where measured |
|---|---|---|
| RAM while processing | **2.26 GB peak** for a 40 s file | psutil sampling, 2026-12-12 |
| RAM while idle (models loaded) | not measured separately; most of the peak is the models | **UNVERIFIED** |
| Startup | ~0.3 s for `VoiceLabeler()` itself; +18–21 s to load the diarizer, +1 s embedding, +2–3 s Whisper on first use | measured |
| CPU load | one core saturated; RTF 2.1–2.4 (40 s audio → ~92 s wall) | measured |
| Disk growth | ~1.5 KB per person + voiceprint; ~5 KB per transcript; log ~1 KB per file | measured from file sizes |
| Cancellation | between stages only: it can stop before diarization, STT, matching or sentence building. **It cannot interrupt a stage already running** — the worst case is waiting for the current stage (up to ~70 s) | by design, `pipeline.py:98-102` |

### 13.5 Behaviour under the priority rule (live questions first)

The module cannot be pre-empted mid-stage. To keep a live question fast, the integrator should:

1. run `process` as a **separate process** (CLI `--background` or its own worker), so the live assistant keeps its own process and its own CPU;
2. set the background process's priority lower than the assistant's (Windows `BelowNormal`);
3. if the machine is too loaded, create the `--cancel-file` to stop the background job at the next stage boundary, and re-submit the file later — nothing is lost, because no JSON is written for a cancelled run and the input file is untouched.

Whether the live assistant should use this module at all for its own speech-to-text is an open question (Q-3): a 2× realtime pipeline is useless for a live conversation.

### 13.6 Things that could clash with other modules

- **Model loading and RAM.** Each process that loads the models takes ~2.3 GB. Two concurrent workers on a 14 GB laptop is the practical ceiling; three will swap. If `face_identifier` also loads torch models, budget together.
- **CPU contention.** Diarization will use 100 % of one core; anything latency-sensitive in the same process will feel it.
- **Database file names.** The default `voice_labeler.db` is relative to the config folder. If two modules keep their own `voice_labeler.db` in different folders, nothing clashes; if they point at the same file, the 30 s busy timeout applies (`db.py:91`).
- **Library versions.** `pyannote.audio 4.2` needs `torch >= 2.x`; `faster-whisper` needs `ctranslate2 4.x`; `numpy 2.5` — a module that pins `numpy 1.x` cannot share this virtual environment. **Recommendation: one virtual environment per module, separate processes.**
- **Ports:** none.
- **Global state:** `ModelManager` is a process-wide singleton (`models.py:30-47`). Two `VoiceLabeler` objects in one process share the models but keep their own database.

### 13.7 Integration checklist

1. `& $py -m voice_labeler preload` runs without error (token, licence, models).
2. `enroll` two test people and confirm `list-people` shows `known` with `prints=1`.
3. Process a short clip and confirm every field in section 3.2 is present.
4. Confirm the transcript's `source.audio_path` points at the file the capture app wrote.
5. Rename an unknown voice and confirm `render` on the **old** transcript shows the new name.
6. Delete that person and confirm they are gone from `list-people` **and** that the old transcript now shows `deleted person`.
7. Start a background job, then create the cancel file, and confirm exit 130 and no JSON.
8. Kill a background job while it is diarizing; confirm no half-written JSON exists and the database still opens.
9. Confirm `person_id`s match what `face_identifier` produces for the same people.
10. Confirm the integrator's timestamps are UTC and that `captured_at` is stored as given.

### 13.8 Open questions for the integrator

- **Q-1:** who owns the transcript files, and who deletes them when the family asks to forget a conversation? This module does not (section 7.5).
- **Q-2:** should unknown voices ever expire? Today `unknown_voice_N` lives forever.
- **Q-3:** should the live assistant reuse this pipeline for its own questions? It is too slow as it is (2× realtime); a separate small Whisper instance would be needed.
- **Q-4:** does anything need an HTTP/queue interface, or is a subprocess call enough?
- **Q-5:** one shared database for faces and voices, or two databases joined by `person_id`?
- **Q-6:** how should the integrator handle the log file, which contains names and must also be deleted on a "forget me" request?

---

## 14. Known limitations, risks and ideas

**What does not work well**

- A third, unenrolled speaker can be merged into an enrolled one and given that person's name (measured: 2 of 3 sentences of a stranger named "nik"; with a forced speaker count the stranger's own cluster still scored 0.581 against nik).
- Overlapping speech is flagged but not separated; the words in the overlap go to whoever dominates the segment.
- Very short utterances (< 3 s) are never named, so quick replies stay "unknown".
- Speaker changes are found well, but sentence ends are 0.5–0.8 s early.
- Long files are not chunked and will be slow.

**Privacy and safety**

- The database contains **voiceprints of real people**. A voiceprint is biometric data: it identifies a person by voice. It must be protected like a password, and deleted when a person asks.
- The log file contains names and person ids.
- Transcripts are plain JSON in a plain folder; anything that can read the folder can read the conversation.
- **Consent:** a visitor who talks in the patient's home is recorded and their voice may be stored as `unknown_voice_N` without them knowing. The product should say so.
- **Wrong names are the safety-critical failure**, because a dementia patient may believe a stranger is a relative. The design (uncertain → no name) helps, but section 11.3 shows it is not enough on its own.
- Nothing in this module is encrypted, and there is no authentication — anyone with the file system can enrol, rename or delete people.

**What I would improve first**

1. Make the speaker-count estimation work when the diarizer says 2 but there are 3 (cluster check on the existing clusters, not only when 1 is reported).
2. Re-calibrate the thresholds on real recordings, and add a "max score margin" rule: if the best and second-best person are close, treat it as uncertain even when the best is above the threshold.
3. Chunk long files.
4. Store the transcript inside the database (or at least record its path) so deletion can find and clean them.
5. A small "verify enrolment" step: record two clips and refuse an enrolment whose two clips are not similar enough.

---

## 15. Issues found while documenting

I did not fix any of these; they are reported only.

**I-1 — The code defaults and the shipped `config.yaml` disagree on four thresholds.** `voice_labeler/config.py:55-60` has `identified_threshold: 0.70`, `uncertain_threshold: 0.50`, `unknown_reuse_threshold: 0.80`, while `config.yaml:64-68` has `0.42`, `0.30`, `0.45`. Consequence: if `config.yaml` is missing or a caller builds a `Config` from an empty file, the module silently behaves very differently (0.70 would refuse most of the matches measured here). Suggested fix: make the defaults equal to the calibrated values, and log which values are in force at startup.

**I-2 — `enroll` hard-codes the user's name.** `pipeline.py:119`: `relation = ... or ("self" if name.lower() == "ami" else "")`. This is a leftover from the test setup. Suggested fix: default to `""` and let the caller pass `self`.

**I-3 — The speaker-count correction only fires when exactly one speaker is found.** `pipeline.py:336-340` checks `len({t[2] for t in regular}) == 1`. The local-TTS test shows the real failure is 2 clusters when there are 3 people. Suggested fix: also run the estimate when the number of clusters is below `max_speakers_auto` and the cluster centroids look separable, or always compare the estimate with the found count.

**I-4 — `_estimate_speaker_count` calls a private method of another object.** `pipeline.py:367` uses `self.embedder._embed_segment(...)`. Suggested fix: make `_embed_segment` public or add a `segment_embedding` method to `SpeakerEmbedder`.

**I-5 — Renaming does not clear a stale `status` in old transcripts.** `render_transcript` (`pipeline.py:441-472`) sets `status` from the person's `kind`, so a person who was `uncertain` becomes `identified` after a rename even though nothing was measured. Also, a `best_guess` in an old transcript is not re-resolved. Suggested fix: recompute or blank `best_guess`, and document that the status in a rendered transcript describes the database, not the measurement.

**I-6 — `Config.save()` fails when the target folder does not exist.** `config.py:124-128` opens the file without `mkdir`. `run_eval.py` happens to create `tests\outputs\eval` first, so it never shows up there. Suggested fix: `out.parent.mkdir(parents=True, exist_ok=True)`.

**I-7 — `logging` file handler failure is only a warning.** `pipeline.py:74-79` catches `OSError` and continues without a log file. That is reasonable, but the warning goes to the console only and the file is silently missing. Suggested fix: also record it in the returned `errors` list.

**I-8 — A reused unknown voice adds a voiceprint every time.** `matcher.py:109-121`: every appearance of the same stranger stores another 1 KB print. Over months this grows without bound and slowly drags the centroid toward recent recordings. Suggested fix: cap the number of prints per unknown voice, as the adaptive path already does for known people.

**I-9 — `uncertain` speakers can never be renamed.** They have `person_id: null` by design (`matcher.py:103-106`), so the family portal cannot say "that was sarah" for an uncertain speaker. Suggested fix: store the candidate `person_id` in a separate field (not `person_id`) so the portal can act on it.

**I-10 — Dead code.** `models.ModelManager.release()` (`models.py:145-158`) is never called; `audio.is_finite()` (`audio.py:160-161`) is never used; `db.slugify` handles the empty-name case that `add_person` already guards. Not harmful, but confusing.

**I-11 — `embedding_inference()` swallows the first model's error.** `models.py:98-107` logs a warning and silently switches to `pyannote/embedding`. If the fallback has a different dimension, every stored voiceprint becomes incompatible and every match is skipped (`matcher.py:54-56`). Suggested fix: refuse to start when the dimension of the configured model differs from the stored `dim`, with a clear message.

**I-12 — Config paths are interpreted relative to the config file, which is easy to trip over.** Calling `cfg.set("storage.db_path", "x.db")` and then `cfg.save("sub/folder/c.yaml")` changes where the database is created (I did exactly this while writing section 3.7 and ended up with a nested `doc_demo\doc_demo\` folder). Suggested fix: resolve to absolute paths inside `Config.path()` and document the behaviour loudly.

**I-13 — `speaker_at` only looks back three turns.** `utterances.py:30` searches `range(max(0, idx - 3), idx + 1)`. In a file with many short turns, a word could fall outside the searched window and get `nearest_speaker` instead. Not observed in practice, but fragile.

---

## 16. Glossary

| Term | Plain meaning |
|---|---|
| **diarization** | working out *who spoke when* in a recording: splitting it into turns and grouping the turns by voice |
| **turn / segment** | one continuous stretch in which the diarizer says one speaker is talking |
| **exclusive diarization** | a version of the turn list where every instant belongs to exactly one speaker (simultaneous speech is assigned to the dominant one) |
| **VAD (voice activity detection)** | deciding which parts of a recording contain speech and which are silence or noise |
| **speaker embedding / voiceprint** | a list of numbers (here 256) that represents a voice, so two voices can be compared numerically |
| **cosine similarity** | a number between −1 and 1 saying how similar two embeddings are in direction; 1 = same voice |
| **centroid** | the average of several voiceprints, used as "the" voiceprint of a person |
| **L2 normalisation** | scaling a vector so its length is exactly 1, which makes the dot product equal the cosine similarity |
| **threshold** | a cut-off value that turns a score into a decision |
| **enrolment** | recording a person once so the system knows their voice |
| **unknown voice** | a voice nobody enrolled, kept under a stable label `unknown_voice_N` |
| **STT / ASR** | speech-to-text: turning audio into written words |
| **word timestamps** | the start and end time of each word, produced by Whisper |
| **utterance** | one sentence in the output, with a speaker label |
| **realtime factor (RTF)** | processing time divided by audio length; 2.0 = twice as long as the audio |
| **int8** | a low-precision number format that makes Whisper run faster and use less memory on CPU |
| **gated model** | a model on Hugging Face that you may only download after logging in and accepting its terms |
| **HF token** | a secret string that proves who you are to Hugging Face; needed for gated models |
| **SQLite** | a database that is a single file, with no server |
| **BLOB** | a database column holding raw bytes (here, an embedding) |
| **VACUUM** | a SQLite command that rewrites the database file, removing deleted data for real |
| **foreign key / ON DELETE CASCADE** | a database rule that deletes related rows automatically |
| **telemetry/log** | a text file recording what the module did |
| **pytest** | the Python test runner used here |
| **fixture** | a pytest helper that prepares something (here: a config, a temporary database) before a test |
| **mock** | a fake stand-in for a real component; this module's tests use **no** mocks for the models |

---

## 17. Appendix

### 17.1 Dependencies, exact versions installed here

```
python 3.12.10
torch 2.15.0+cpu           (CPU wheel index)
torchaudio 2.11.1+cpu
pyannote.audio 4.2.0
faster-whisper 1.2.1
ctranslate2 4.9.2
soundfile 0.14.0
numpy 2.5.5
scipy 1.18.1
PyYAML 6.0.4
psutil 7.2.2
huggingface-hub 2.7.0
hf_xet 1.8.2
pytest 9.0.1
kokoro 0.9.4 (+ misaki[en], + spaCy en_core_web_sm 3.8.0, downloaded by kokoro itself)   # test material only
```

System tools: `ffmpeg` (on PATH), Windows 11.

### 17.2 Change log of what was built, in order

1. Created `voice-system\` and the virtual environment; installed CPU torch, pyannote.audio, faster-whisper.
2. `scripts\download_models.py`: downloaded the three models and introspected the real pyannote 4.2 API (`DiarizeOutput` with `speaker_diarization` and `exclusive_speaker_diarization`; `Inference.crop` returns an array with norm ≈ 2.4).
3. Wrote the module: config, db, audio/VAD, models, embeddings, matcher, stt, utterances, pipeline, cli.
4. Built the first test audio with cloud TTS (`tests\make_test_audio.py`), then found community-1 under-counts speakers → wrote `_estimate_speaker_count` and `split_single_speaker` (turns clip 55 % → 92 %).
5. Calibrated thresholds with `calibrate` and set `config.yaml` to 0.42 / 0.30 / 0.45.
6. Wrote `tests\run_eval.py` (37/46 = 80.4 %, RTF 1.85, peak 2.6 GB) and `tests\smoke_cli.py`; the smoke test found two bugs (CLI ignoring `--out`; `render` treating the transcript path as the config path), both fixed.
7. Wrote the README and unit/integration tests.
8. 2026-12-12 evening: installed Kokoro-82M locally, generated `tests\audio_local\*` on the CPU, ran the full pipeline four times, produced `readback.wav`, wrote `LOCAL_TTS_E2E_REPORT.md`.
9. 2026-12-12: this documentation pass.

### 17.3 Commands that produced the numbers in this document

```powershell
# versions and model sizes (section 0, 5.2)
& $py -c "import sys,platform;print(sys.version.split()[0], platform.platform())"
& $py -c "import torch;print(torch.__version__, torch.cuda.is_available())"
# sizes: os.walk over %USERPROFILE%\.cache\huggingface\hub

# all tests (section 11.1, 11.2)
$env:RUN_SLOW="1"; & $py -m pytest -q tests          # 19 passed in 171.20 s

# local end-to-end (section 11.3) — see LOCAL_TTS_E2E_REPORT.md section 9
& $py -m voice_labeler --config config_local_test.yaml enroll --name ami --relation self --audio tests\audio_local\enroll_ami.wav
& $py -m voice_labeler --config config_local_test.yaml enroll --name nik --relation "friend of ami" --audio tests\audio_local\enroll_nik.wav
& $py -m voice_labeler --config config_local_test.yaml process tests\audio_local\convo.wav --captured-at 2026-12-12T22:21:00 --out tests\outputs_local\convo.json
& $py -m voice_labeler --config config_local_test3.yaml process tests\audio_local\convo.wav --out tests\outputs_local\three\convo3.json

# calibrate (section 11.6)
& $py -m voice_labeler --config config_local_test.yaml calibrate

# real rename / list / delete outputs (section 3.7) on a throwaway database
& $py -m voice_labeler --config tests\outputs_local\doc_demo\demo_config.yaml rename p_unknown_voice_1 --name sarah --relation "daughter of ami"
& $py -m voice_labeler --config tests\outputs_local\doc_demo\demo_config.yaml list-people
& $py -m voice_labeler --config tests\outputs_local\doc_demo\demo_config.yaml delete p_unknown_voice_1 --yes
```

---

## Self-check

- **Every file in the module folder appears in section 4 and in section 9.** Checked against a recursive file listing (section 4 covers all of them; generated and downloaded files are marked `[G]`/`[X]` and are excluded from section 9 on purpose, with the exclusion stated at the end of section 9). The three `config*.yaml` files are documented key by key in 5.4 instead of line by line.
- **Every function and class appears in section 9.** Checked file by file: `Config`, `_deep_merge`, `default_config_path`; `VoiceStore` and its 13 methods; the 7 audio functions; `ModelManager` and `hf_token`; `SpeakerEmbedder`, `turn_overlaps`; `Matcher`, `display_label`; `transcribe`; `build_utterances`, `speaker_at`, `nearest_speaker`, `turns_from_annotation`, `_join_words`; `VoiceLabeler` and its 16 methods; `CancelledError`, `StageError`, `_now_iso`, `_setup_logging`; every CLI command; every test function; every script.
- **Every config key and environment variable appears in section 5.** 5.3 lists `HF_TOKEN`, `HUGGING_FACE_HUB_TOKEN`, `HUGGINGFACE_TOKEN`, `VOICE_LABELER_CONFIG`, `RUN_SLOW`; 5.4 lists all 38 keys of `config.yaml` plus the four defaults that differ.
- **Every field in every JSON the module produces appears in section 3.** The transcript, `enroll`, `rename`, `delete`, `list-people`, `calibrate`, `preload` and the `errors[]` entries.
- **Every number came from a run I did.** Exceptions, clearly marked: the per-clip evaluation numbers in 11.4 and the CLI smoke result in 11.5 were measured earlier today in this same session (their report files are cited) but not re-run while writing; everything else (tests, local end-to-end, calibrate, rename/delete, versions, model sizes) was run while writing this document.
- **A stranger could run the module using only this document:** install (5.1), licence step (5.2), environment (5.3), config (5.4), commands (5.5) and the failure guide (section 12) are complete.
- **Marked UNVERIFIED:** idle RAM with models loaded (13.4); whether the live assistant can reuse this module in real time (1.3, 13.5). **Marked NOT RUN:** files longer than 40 s, real human audio, languages other than English, more than 3 speakers, the energy-VAD fallback, concurrent database writers, `ModelManager.release()`, the CLI `preload` command, and the re-runs noted above.

---

# Part B - code walkthrough (one section per source file, same order as section 9)

This part is the concatenation of the 29 files in `code_walkthrough\`, in numeric order, exactly as they appear on disk.

---

<!-- walkthrough file: code_walkthrough\01_init.md -->

# `voice_labeler/__init__.py` (5 lines)

**Purpose:** marks the folder as a Python package and decides what `from voice_labeler import ...` gives you. Nothing else lives here.

**Who calls it:** Python itself, on any `import voice_labeler`; also `voice_labeler/cli.py:19` and every test and script.

**Imports:** none of its own — it re-exports from `.config` and `.pipeline`.

```
1  """voice_labeler — offline speaker-labelled transcription for the memory aid."""
2  from .config import Config
3  from .pipeline import CancelledError, StageError, VERSION, VoiceLabeler
4
5  __all__ = ["VoiceLabeler", "Config", "CancelledError", "StageError", "VERSION"]
6  __version__ = VERSION
```

- Line 1: the package docstring, used by `help(voice_labeler)`.
- Line 2: makes `Config` reachable as `voice_labeler.Config`.
- Line 3: makes the main class and the two exception types reachable from the package root. **Side effect:** importing the package therefore imports `pipeline`, which imports `numpy` and the module's own helpers, but **not** torch or pyannote — those are imported lazily inside `ModelManager` when a model is actually loaded. This is why the unit tests run in about a second.
- Line 5: `__all__` lists the public names, so `from voice_labeler import *` only gives those five.
- Line 6: `__version__ = VERSION` ties the package version to the single constant in `pipeline.py:40`, so there is one place to change it.

**Edge cases:** none — there is no logic. **Fragile parts:** none, but note that because `pipeline` is imported here, a broken import anywhere in the pipeline chain breaks `import voice_labeler` itself.

---

<!-- walkthrough file: code_walkthrough\02_main.md -->

# `voice_labeler/__main__.py` (4 lines)

**Purpose:** makes `python -m voice_labeler ...` work. Python runs this file when the package is executed as a module; without it, `-m` fails with "No module named voice_labeler.__main__".

**Who calls it:** the user's terminal, `tests/smoke_cli.py:24` (through `subprocess`), and `voice_labeler/cli.py:52` when it re-launches itself in the background.

```
1  import sys
2
3  from .cli import main
4
5  if __name__ == "__main__":
6      sys.exit(main())
```

- Line 1: `sys` is only needed for `sys.exit`.
- Line 3: imports the CLI entry point. This import pulls in `pipeline`, which pulls in `numpy` — but still no torch until a model is used.
- Line 5: the standard guard. It is always true when run with `-m`, and it keeps the file harmless if someone imports it by accident.
- Line 6: `main()` returns an integer exit code (0 ok, 1 error, 130 cancelled — see `cli.py:188-197`) and `sys.exit` turns it into the process exit code. This is what `smoke_cli.py` checks for the cancellation test.

**Side effects:** starts the logging setup and opens the database, because `main()` builds a `VoiceLabeler` for whichever subcommand was asked for. **Edge cases:** none here; argument errors are handled by `argparse` inside `cli.build_parser()`, which exits with code 2 and prints usage.

---

<!-- walkthrough file: code_walkthrough\03_config.md -->

# `voice_labeler/config.py` (129 lines)

**Purpose:** loads `config.yaml`, merges it over built-in defaults, and gives the rest of the module a single object with dotted access (`cfg.get("matching.identified_threshold")`) and path resolution relative to the config file.

**Imports and why:**
- `copy` — `deepcopy` so that merging never mutates the module-level `DEFAULTS`.
- `os` — reading the `VOICE_LABELER_CONFIG` environment variable.
- `pathlib.Path` — all file paths.
- `typing.Any` — the values in the config dict can be of any type.
- `yaml` (PyYAML) — reads and writes `config.yaml`.

**Who calls it:** `pipeline.py:84` (`Config.load`), `cli.py` indirectly, `tests/test_unit.py`, `tests/run_eval.py:132`, `tests/test_integration.py:25`, and the scripts.

## The defaults (lines 16–65)

```
16  DEFAULTS: dict[str, Any] = {
17      "diarization": {
18          "model": "pyannote/speaker-diarization-community-1",
19          "use_exclusive": True,
...
29          "max_speakers_auto": 4,
30      },
31      "embedding": { ... },
37      "stt": { "model": "small", "device": "cpu", "compute_type": "int8", "beam_size": 5, ... },
48      "vad": { "threshold": 0.5, ... },
55      "matching": {
56          "identified_threshold": 0.70,
57          "uncertain_threshold": 0.50,
58          "min_speech_s": 3.0,
59          "unknown_reuse_threshold": 0.80,
60      },
61      "adaptive_voiceprint": {"enabled": False, "min_score": 0.90, "max_prints_per_person": 5},
62      "utterances": {"max_gap_s": 0.60, "break_on_sentence_end": True, "overlap_min_s": 0.30},
63      "storage": {"db_path": "voice_labeler.db", "output_dir": "outputs"},
64      "logging": {"level": "INFO", "file": "voice_labeler.log"},
65  }
```

A plain nested dict of every setting, grouped by stage. It is the **fallback** only: anything present in `config.yaml` wins. **Note (issue I-1 in MODULE_DOCS section 15):** lines 56–59 disagree with the calibrated `config.yaml` (0.42 / 0.30 / 0.45). If the YAML file is missing, the module would behave much more strictly than measured.

## `_deep_merge(base, override)` (lines 68–75)

```
68  def _deep_merge(base: dict, override: dict) -> dict:
69      out = copy.deepcopy(base)
70      for key, value in (override or {}).items():
71          if isinstance(value, dict) and isinstance(out.get(key), dict):
72              out[key] = _deep_merge(out[key], value)
73          else:
74              out[key] = value
75      return out
```

- Line 69: copies the defaults, so the global `DEFAULTS` is never modified.
- Line 70: `or {}` makes a `None` override (an empty YAML file) safe.
- Lines 71–72: if both sides are dicts, recurse — so a YAML file that sets only `matching.identified_threshold` keeps all the other `matching` keys from the defaults.
- Lines 73–74: otherwise the override replaces the value outright. A YAML `null` therefore **sets** the value to `None`, which is how `clustering_threshold: null` is meant to be read.

**Edge cases it does not handle:** a YAML file with a key of the wrong type (e.g. `matching: 5`) would replace the whole group with `5`, and every later `cfg.get("matching.x")` would return the default `None`. Nothing validates types.

## `default_config_path()` (lines 78–82)

```
78  def default_config_path() -> Path:
79      env = os.environ.get("VOICE_LABELER_CONFIG")
80      if env:
81          return Path(env).expanduser().resolve()
82      return (Path(__file__).resolve().parent.parent / "config.yaml").resolve()
```

- Line 79–81: an environment variable wins, so a deployment can point at a different file without code changes.
- Line 82: otherwise `voice_labeler/config.py` → parent (`voice_labeler`) → parent (`voice-system`) → `config.yaml`. This means the module always finds the YAML **next to the package**, no matter what the current working directory is.

## `class Config` (lines 85–128)

```
85  class Config:
86      """Dict-like config with dotted access: cfg.get("matching.identified_threshold")."""
87
88      def __init__(self, data: dict[str, Any], base_dir: Path):
89          self.data = data
90          self.base_dir = base_dir
```

- Line 89: `data` is the fully merged dict. Code that needs a whole group (for example `pipeline.py:126`: `self.cfg.data["vad"]`) reads it directly.
- Line 90: `base_dir` is the folder of the config file; every relative path in the file is resolved against it.

### `Config.load(cls, path=None)` (lines 92–99)

```
92      @classmethod
93      def load(cls, path: str | Path | None = None) -> "Config":
94          cfg_path = Path(path).expanduser().resolve() if path else default_config_path()
95          raw: dict[str, Any] = {}
96          if cfg_path.exists():
97              with open(cfg_path, "r", encoding="utf-8") as fh:
98                  raw = yaml.safe_load(fh) or {}
99          return cls(_deep_merge(DEFAULTS, raw), cfg_path.parent)
```

- Line 94: `expanduser()` allows `~` paths; `resolve()` makes the path absolute, which is what makes `base_dir` trustworthy.
- Lines 96–98: **a missing config file is not an error** — you silently get the defaults. This is convenient for tests but hides typos in a path (issue I-1).
- Line 99: `base_dir` is the config file's folder, even when the file does not exist (then it is the folder it *would* have been in).

### `get(dotted, default=None)` (lines 101–107)

```
101      def get(self, dotted: str, default: Any = None) -> Any:
102          node: Any = self.data
103          for part in dotted.split("."):
104              if not isinstance(node, dict) or part not in node:
105                  return default
106              node = node[part]
107          return node
```

Walks the dict one dot-separated part at a time and returns `default` as soon as a part is missing or the node is not a dict. That single behaviour is why every call site can say `cfg.get("stt.beam_size", 5)` without worrying about a malformed config. Note that a value explicitly set to `null` returns `None`, **not** the default — call sites that want a fallback for `None` check it themselves (for example `pipeline.py:328`).

### `set(dotted, value)` (lines 109–114)

```
109      def set(self, dotted: str, value: Any) -> None:
110          parts = dotted.split(".")
111          node = self.data
112          for part in parts[:-1]:
113              node = node.setdefault(part, {})
114          node[parts[-1]] = value
```

Creates intermediate dicts as needed and assigns the last part. Used by the tests to force thresholds, and by `run_eval.py` to point at a throwaway database. **It only changes the in-memory copy** — nothing is written to disk unless `save()` is called.

### `path(dotted)` (lines 116–122)

```
116      def path(self, dotted: str) -> Path:
117          """Resolve a path-valued setting relative to the config file directory."""
118          value = self.get(dotted)
119          if value is None:
120              raise KeyError(f"config value {dotted!r} is not set")
121          p = Path(value)
122          return p if p.is_absolute() else (self.base_dir / p).resolve()
```

- Line 118: reads the raw string.
- Lines 119–120: a missing value is a programming error, so it raises instead of guessing.
- Lines 121–122: absolute paths pass through; relative ones are joined onto the config folder. This is what lets `storage.db_path: voice_labeler.db` mean "next to the config file" from any working directory. **Sharp edge (issue I-12):** if a caller `set()`s a relative path and then `save()`s the config somewhere else, the meaning of the path changes silently — I hit exactly this while writing section 3.7 of MODULE_DOCS.

### `save(path=None)` (lines 124–128)

```
124      def save(self, path: str | Path | None = None) -> Path:
125          out = Path(path).resolve() if path else (self.base_dir / "config.yaml")
126          with open(out, "w", encoding="utf-8") as fh:
127              yaml.safe_dump(self.data, fh, sort_keys=False, allow_unicode=True)
128          return out
```

- Line 125: defaults to overwriting the file this config came from. Note `Path(path).resolve()` **without** `expanduser`, unlike `load`.
- Line 127: `sort_keys=False` keeps the section order readable; `allow_unicode=True` lets names with accents survive.
- **Bug (issue I-6):** there is no `out.parent.mkdir(...)`, so saving into a folder that does not exist raises `FileNotFoundError`. I hit this when creating the demo config for MODULE_DOCS section 3.7.

**Summary of what this file writes:** only `save()`, and only the config file. **What it reads:** `config.yaml` and one environment variable. **Exceptions it can raise:** `FileNotFoundError` (save into a missing folder), `yaml.YAMLError` (malformed YAML — not caught, so it propagates to the CLI's generic handler), `KeyError` from `path()`.

---

<!-- walkthrough file: code_walkthrough\04_db.md -->

# `voice_labeler/db.py` (272 lines)

**Purpose:** all SQLite storage for the module — people, their voiceprints and a tiny key/value table — plus the vector helpers that the rest of the code shares (`pack_embedding`, `unpack_embedding`, `normalize`, `merge_embeddings`).

**Imports and why:**
- `sqlite3` — the database itself (a single file, no server).
- `threading` — an `RLock` so that two threads in one process cannot use the connection at the same time.
- `uuid` — random `print_id`s and the fallback id in `slugify`.
- `re` — turning names into slugs.
- `contextmanager` — the `_conn()` helper.
- `datetime`, `timezone` — UTC timestamps.
- `Path` — the database path.
- `numpy` — embeddings.

**Who calls it:** `pipeline.py` (creates a `VoiceStore` at line 86 and uses it throughout), `matcher.py` (imports `VoiceStore`, `normalize`), `embeddings.py` (imports `merge_embeddings`, `normalize`), `tests/test_unit.py`.

## The schema (lines 25–50)

```
25  SCHEMA = """
26  CREATE TABLE IF NOT EXISTS persons (
27      person_id     TEXT PRIMARY KEY,
28      name          TEXT NOT NULL DEFAULT '',
29      relation      TEXT NOT NULL DEFAULT '',
30      kind          TEXT NOT NULL CHECK (kind IN ('known', 'unknown')),
31      created_at    TEXT NOT NULL,
32      updated_at    TEXT NOT NULL
33  );
34
35  CREATE TABLE IF NOT EXISTS voiceprints (
36      print_id      TEXT PRIMARY KEY,
37      person_id     TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
38      embedding     BLOB NOT NULL,
39      dim           INTEGER NOT NULL,
40      source        TEXT NOT NULL DEFAULT '',
41      quality       REAL,
42      created_at    TEXT NOT NULL
43  );
44  CREATE INDEX IF NOT EXISTS idx_voiceprints_person ON voiceprints(person_id);
45
46  CREATE TABLE IF NOT EXISTS meta (
47      key           TEXT PRIMARY KEY,
48      value         TEXT NOT NULL
49  );
50  """
```

- `persons` holds both real people and persistent unknown voices, distinguished by `kind`. The `CHECK` constraint means the database itself refuses any other value — a good safety net, because `matcher.py` branches on `kind == "known"`.
- `voiceprints.person_id` is a **foreign key with `ON DELETE CASCADE`**, so deleting a person row also removes their voiceprints even if the explicit `DELETE` in `delete_person` were removed. The cascade only works because every connection turns on `PRAGMA foreign_keys` (line 92) — SQLite ignores foreign keys by default.
- `embedding BLOB` holds float32 bytes. `dim` is stored next to it so a later model change can be detected instead of silently comparing 256 numbers with 192.
- `idx_voiceprints_person` makes "all prints of person X" fast; without it, `centroids()` would scan the whole table for every person.
- `meta` is a key/value store; today it only holds `unknown_counter`.
- Every statement uses `IF NOT EXISTS`, so `__init__` can run the script on every start without harm.

## Helpers (lines 53–77)

```
53  def utcnow() -> str:
54      return datetime.now(timezone.utc).isoformat(timespec="seconds")
```

UTC, ISO-8601, seconds precision, for example `2026-12-12T16:39:30+00:00`. Using UTC everywhere in the database means transcripts processed in different time zones still sort correctly. The `+00:00` suffix is explicit, so nobody can mistake it for local time.

```
57  def pack_embedding(vec: np.ndarray) -> bytes:
58      v = np.asarray(vec, dtype=np.float32).ravel()
59      n = float(np.linalg.norm(v))
60      if n > 0:
61          v = v / n
62      return v.astype(np.float32).tobytes()
```

- Line 58: accepts any array-like and flattens it to 1-D float32.
- Lines 59–61: **normalises on the way in**. This is the key invariant of the whole storage layer: every stored embedding has length 1, so the matcher can use a plain dot product instead of a full cosine computation, and a zero vector is stored as zeros rather than raising a division error.
- Line 62: raw little-endian bytes, 1024 bytes for 256 dimensions.

```
65  def unpack_embedding(blob: bytes) -> np.ndarray:
66      return np.frombuffer(blob, dtype=np.float32).copy()
```

`np.frombuffer` is a view on the bytes; `.copy()` detaches it so the array stays valid after the sqlite row is garbage-collected.

```
69  def normalize(vec: np.ndarray) -> np.ndarray:
70      v = np.asarray(vec, dtype=np.float32).ravel()
71      n = float(np.linalg.norm(v))
72      return v / n if n > 0 else v
```

The same normalisation without the packing, used by the matcher and the embeddings module.

```
75  def slugify(text: str) -> str:
76      slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
77      return slug or uuid.uuid4().hex[:6]
```

`"Nik"` → `nik`; `"friend of ami"` → `friend_of_ami`; an empty or punctuation-only name falls back to six random hex characters so that a `person_id` always exists. Only used for person ids today (not for relations).

## `class VoiceStore` (lines 80–259)

### `__init__` (lines 81–86)

```
81      def __init__(self, db_path: str | Path):
82          self.db_path = Path(db_path)
83          self.db_path.parent.mkdir(parents=True, exist_ok=True)
84          self._lock = threading.RLock()
85          with self._conn() as conn:
86              conn.executescript(SCHEMA)
```

- Line 83: creates the folder, so `storage.db_path: tests/outputs_local/x.db` works even when `tests/outputs_local` does not exist. (Compare issue I-6 in `Config.save`, which lacks this.)
- Line 84: a re-entrant lock, because `add_person` is sometimes called from code that already holds it.
- Lines 85–86: runs the schema. On an existing database this is a no-op.

### `_conn()` (lines 88–97)

```
88      @contextmanager
89      def _conn(self) -> Iterator[sqlite3.Connection]:
90          with self._lock:
91              conn = sqlite3.connect(self.db_path, timeout=30)
92              conn.execute("PRAGMA foreign_keys = ON")
93              try:
94                  yield conn
95                  conn.commit()
96              finally:
97                  conn.close()
```

- Line 90: serialises all database use **inside this process**.
- Line 91: a new connection per operation, with a 30 s busy timeout, so a second **process** (for example a background job) waits instead of failing immediately.
- Line 92: turns foreign keys on for this connection; SQLite resets this per connection, which is why it is here and not in the schema.
- Lines 93–97: commits when the block ends normally and always closes. If the body raises, the exception propagates and the connection is closed **without** commit, so a partial write is rolled back — but the exception is not swallowed, which is what callers expect.

**What it does not handle:** a connection that dies mid-transaction (SQLite rolls back on close), and read-only file systems (the connect would fail).

### People

```
100     def add_person(self, name: str, relation: str, kind: str = "known", person_id: str | None = None) -> str:
102         base = person_id or f"p_{slugify(name)}"
103         person_id = base
104         now = utcnow()
105         with self._conn() as conn:
106             suffix = 2
107             while conn.execute("SELECT 1 FROM persons WHERE person_id = ?", (person_id,)).fetchone():
108                 person_id = f"{base}_{suffix}"
109                 suffix += 1
110             conn.execute(
111                 "INSERT INTO persons(person_id, name, relation, kind, created_at, updated_at)"
112                 " VALUES (?,?,?,?,?,?)",
113                 (person_id, name, relation, kind, now, now),
114             )
115         return person_id
```

- Line 102: the caller can force an id (`matcher.py` passes `p_unknown_voice_N`); otherwise it is derived from the name.
- Lines 106–109: the uniqueness loop. `p_ami` → `p_ami_2` → `p_ami_3`. It is a read-then-write, so two processes adding the same name at the same instant could race; in practice only one enrolment runs at a time.
- Lines 110–114: a parameterised insert, so a name with an apostrophe is safe.
- Line 115: the caller gets back the id it must store (the `enroll` result and every unknown voice depend on this).

`get_person` (117–133) selects the six columns and rebuilds a dict, returning `None` when the id is unknown — every caller checks for `None`. `find_person_by_name` (135–141) matches `lower(name)` and **only** `kind='known'`, so re-enrolling "nik" updates nik instead of creating a second person, while an unknown voice called `unknown_voice_1` can never be found by a human name. It does two queries (the id, then `get_person`) rather than one join — slightly wasteful, harmless.

```
143     def rename_person(self, person_id: str, name: str, relation: str) -> None:
144         with self._conn() as conn:
145             conn.execute(
146                 "UPDATE persons SET name = ?, relation = ?, kind = 'known', updated_at = ?"
147                 " WHERE person_id = ?",
148                 (name, relation, utcnow(), person_id),
149             )
```

Note line 146: renaming **also sets `kind='known'`**. That is exactly what makes "the family names an unknown voice" work — one call turns `unknown_voice_1` into a real person, and every old transcript that stored `person_id` shows the new name after `render_transcript`. The `person_id` itself is not changed (issue: the id still says `unknown_voice_1`, which is intentional so old references keep working).

```
151     def delete_person(self, person_id: str) -> bool:
154         with self._conn() as conn:
155             conn.execute("DELETE FROM voiceprints WHERE person_id = ?", (person_id,))
156             cur = conn.execute("DELETE FROM persons WHERE person_id = ?", (person_id,))
157             deleted = cur.rowcount > 0
158         if deleted:
160             with self._lock:
161                 vacuum = sqlite3.connect(self.db_path, isolation_level=None, timeout=30)
162                 try:
163                     vacuum.execute("VACUUM")
164                 finally:
165                     vacuum.close()
166         return deleted
```

- Line 155: the explicit delete of the voiceprints, even though the cascade would do it — belt and braces, and it works even if foreign keys were off.
- Line 157: `rowcount > 0` tells the caller whether anything was actually removed, which `pipeline.delete_person` turns into a `KeyError` beforehand anyway.
- Lines 159–165: **`VACUUM` on a separate autocommit connection**. `VACUUM` cannot run inside a transaction, and the normal `_conn()` always commits; `isolation_level=None` puts this connection in autocommit mode. The lock keeps other threads out while the file is being rewritten. This is what makes deletion real: without it the deleted voiceprint bytes could still be recovered from the file. It rewrites the whole database, so it is slow on a large file (milliseconds at this size).

`list_persons` (168–186) is a `LEFT JOIN` with `COUNT(v.print_id)`, so people with zero voiceprints still appear; `GROUP BY p.person_id` is what makes the count per person. Sorted by `kind` then `name`, which puts `known` before `unknown` alphabetically — a small presentation choice.

### Voiceprints

```
189     def add_voiceprint(self, person_id, embedding, source="", quality=None) -> str:
196         print_id = f"vp_{uuid.uuid4().hex[:8]}"
197         emb = np.asarray(embedding, dtype=np.float32).ravel()
198         with self._conn() as conn:
199             conn.execute("INSERT INTO voiceprints(...) VALUES (?,?,?,?,?,?,?)",
202                          (print_id, person_id, pack_embedding(emb), emb.size, source, quality, utcnow()))
204             conn.execute("UPDATE persons SET updated_at = ? WHERE person_id = ?", (utcnow(), person_id))
207         return print_id
```

- Line 196: random id, no meaning, 32 bits of entropy — enough for this scale.
- Line 202: `pack_embedding` normalises, and `emb.size` is written as `dim` — so the stored dimension always describes the stored blob.
- Line 204: touches the person so `updated_at` reflects "this person's voice changed".
- If `person_id` does not exist, line 199 fails with an `IntegrityError` (foreign key), which is the behaviour we want: no orphan voiceprints.

`voiceprints(person_id=None)` (209–228) returns every print as a dict with the **unpacked** numpy array; ordering by `created_at` gives a deterministic centroid. `count_voiceprints` (230–235) is used by `enroll` (to report `n_voiceprints`) and by the adaptive cap.

```
237     def centroids(self) -> dict[str, np.ndarray]:
239         grouped: dict[str, list[np.ndarray]] = {}
240         for vp in self.voiceprints():
241             grouped.setdefault(vp["person_id"], []).append(vp["embedding"])
242         return {pid: normalize(np.mean(np.stack(v), axis=0)) for pid, v in grouped.items()}
```

Loads **every** voiceprint in the database, groups by person, averages, re-normalises. `np.stack` needs at least one vector per group, which is guaranteed by the grouping. Because it loads everything, the matcher's cost grows linearly with the number of people — negligible at this scale (a few KB), but it is the reason `matcher._scores` re-reads the database on every call instead of caching.

### Meta

```
245     def next_unknown_index(self) -> int:
246         with self._conn() as conn:
247             row = conn.execute("SELECT value FROM meta WHERE key = 'unknown_counter'").fetchone()
248             nxt = int(row[0]) + 1 if row else 1
249             conn.execute(
250                 "INSERT INTO meta(key, value) VALUES('unknown_counter', ?)"
251                 " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
252                 (str(nxt),),
253             )
254         return nxt
```

Increments and returns the next unknown-voice number in one transaction. `ON CONFLICT ... DO UPDATE` is SQLite's upsert, so the first call inserts and later calls update. `unknown_index()` (256–259) reads the current value without changing it (not used by the pipeline today).

## `merge_embeddings(vectors, weights=None)` (lines 262–271)

```
262 def merge_embeddings(vectors, weights=None) -> np.ndarray:
264     vecs = [np.asarray(v, dtype=np.float32).ravel() for v in vectors]
265     if not vecs:
266         raise ValueError("no embeddings to merge")
267     w = np.asarray(list(weights) if weights is not None else np.ones(len(vecs)), dtype=np.float32)
268     if w.sum() <= 0:
269         w = np.ones(len(vecs), dtype=np.float32)
270     w = w / w.sum()
271     return normalize(np.sum(np.stack([v * wi for v, wi in zip(vecs, w)]), axis=0))
```

The duration-weighted average described in MODULE_DOCS section 8.5. Line 265 turns "nothing to average" into a clear error instead of a confusing numpy failure. Lines 268–269 handle the degenerate case where all durations are zero (then it averages equally). Line 270 normalises the weights so they sum to 1, and line 271 multiplies and sums.

**Who calls it:** `embeddings.py:77` (per-speaker voiceprint) and nowhere else.

**Summary of side effects:** every method opens and closes its own SQLite connection; `delete_person` rewrites the database file. **Exceptions:** `sqlite3.IntegrityError` (unknown person on `add_voiceprint`), `sqlite3.OperationalError` ("database is locked" after 30 s), `ValueError` from `merge_embeddings`.

---

<!-- walkthrough file: code_walkthrough\05_audio.md -->

# `voice_labeler/audio.py` (130 lines)

**Purpose:** everything between "a file on disk" and "a 16 kHz mono float32 array with known speech regions": hashing, decoding, resampling, voice activity detection (VAD) and two small measurements.

**Imports and why:**
- `hashlib` — SHA-256 of the file.
- `logging` — a module logger (`voice_labeler.audio`).
- `math` — `math.isfinite` in `is_finite`.
- `subprocess` — calling `ffmpeg` for formats libsndfile cannot read.
- `tempfile` — the temporary `.wav` ffmpeg writes.
- `pathlib.Path`, `numpy`.

`soundfile` and `scipy.signal` are imported **inside functions**, not at the top, so importing this module stays cheap and a missing audio library only fails when audio is actually used.

**Who calls it:** `pipeline.py` (load, VAD, speech seconds), `cli.py` indirectly, `scripts/probe_*.py`, `tests/run_eval.py` indirectly.

```
19  TARGET_SR = 16_000
```

Both pyannote and faster-whisper want 16 kHz mono; doing the conversion once here means no later stage has to think about sample rates.

## `sha256_file(path)` (lines 22–27)

```
22  def sha256_file(path: str | Path) -> str:
23      h = hashlib.sha256()
24      with open(path, "rb") as fh:
25          for chunk in iter(lambda: fh.read(1 << 20), b""):
26              h.update(chunk)
27      return h.hexdigest()
```

Reads the file in 1 MB chunks instead of loading it, so hashing a large audio file costs almost no memory. `iter(callable, sentinel)` loops until `read` returns `b""`. The digest ends up in `source.sha256`, which lets the integrator detect the same file processed twice. **Measured:** the 40 s file hashed in a fraction of the 1.9 s load stage.

## `_decode_with_ffmpeg(path)` (lines 30–45)

```
30  def _decode_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
32      with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
33          tmp_path = tmp.name
34      try:
35          subprocess.run(
36              ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(TARGET_SR), tmp_path],
37              check=True, capture_output=True,
38          )
40          import soundfile as sf
42          data, sr = sf.read(tmp_path, dtype="float32", always_2d=False)
43          return np.asarray(data), int(sr)
44      finally:
45          Path(tmp_path).unlink(missing_ok=True)
```

- Lines 32–33: Windows cannot reopen a file that `NamedTemporaryFile` still holds open, so the handle is closed (`delete=False`) and the name reused.
- Line 36: `-ac 1` mixes to mono, `-ar 16000` resamples, `-y` overwrites, `-v error` keeps ffmpeg quiet. ffmpeg does the decoding *and* the conversion in one step.
- Line 37: `check=True` raises `CalledProcessError` if ffmpeg fails (for example the file is not audio at all) — that exception propagates out of `load_audio` and becomes `StageError("load")` in the pipeline.
- Lines 44–45: the temporary file is removed **even if something raised**.

**Not handled:** a machine without ffmpeg gets `FileNotFoundError` from `subprocess`, which is also turned into a load error. There is no check for ffmpeg's presence up front.

## `_resample(audio, sr, target)` (lines 48–56)

```
48  def _resample(audio: np.ndarray, sr: int, target: int = TARGET_SR) -> np.ndarray:
49      if sr == target:
50          return audio.astype(np.float32, copy=False)
51      from math import gcd
53      from scipy.signal import resample_poly
55      g = gcd(sr, target)
56      return resample_poly(audio, target // g, sr // g).astype(np.float32)
```

- Lines 49–50: the common case (already 16 kHz) is free and does not even copy.
- Line 55: reduces the ratio, so 44 100 → 16 000 becomes up 160 / down 441 instead of the raw numbers.
- Line 56: polyphase resampling, which is both fast and high quality; the result is cast back to float32 because `resample_poly` returns float64.

## `load_audio(path, target_sr)` (lines 59–76)

```
59  def load_audio(path: str | Path, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
61      path = Path(path)
62      if not path.exists():
63          raise FileNotFoundError(f"audio file not found: {path}")
64      try:
65          import soundfile as sf
67          data, sr = sf.read(str(path), dtype="float32", always_2d=False)
68          if getattr(data, "ndim", 1) > 1:
69              data = data.mean(axis=1)
70          return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr
71      except Exception as exc:  # noqa: BLE001 - libsndfile raises many types
72          log.debug("soundfile failed for %s (%s); trying ffmpeg", path, exc)
73          data, sr = _decode_with_ffmpeg(path)
74          if data.ndim > 1:
75              data = data.mean(axis=1)
76          return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr
```

- Lines 62–63: a clear message before any library is involved.
- Line 67: always float32; `always_2d=False` keeps mono files 1-D.
- Line 68–69: stereo or multi-channel is averaged to mono — a simple downmix, which is fine for speech.
- Lines 71–76: **any** exception from soundfile triggers the ffmpeg path. That deliberately includes "file not found" style errors from libsndfile for formats it does not know. The `# noqa: BLE001` comment marks that the broad catch is intentional: libsndfile raises `LibsndfileError`, `RuntimeError` and `ValueError` depending on the problem.

The return is `(waveform, TARGET_SR)` — always the target rate, which is why the second element is `target_sr` and not the file's own rate. Callers that need the original rate do not exist.

## VAD

### `_silero_segments(audio, sr, vad_cfg)` (lines 80–96)

```
80  def _silero_segments(audio, sr, vad_cfg) -> list[dict] | None:
82      try:
83          from faster_whisper.vad import VadOptions, get_speech_timestamps
85          options = VadOptions(
86              threshold=float(vad_cfg["threshold"]),
87              min_speech_duration_ms=int(vad_cfg["min_speech_duration_ms"]),
88              min_silence_duration_ms=int(vad_cfg["min_silence_duration_ms"]),
89              max_speech_duration_s=float(vad_cfg["max_speech_duration_s"]),
90              speech_pad_ms=int(vad_cfg["speech_pad_ms"]),
91          )
92          raw = get_speech_timestamps(audio, options, sampling_rate=sr)
93          return [{"start": r["start"] / sr, "end": r["end"] / sr} for r in raw]
94      except Exception as exc:  # noqa: BLE001
95          log.warning("Silero VAD unavailable (%s); falling back to energy VAD", exc)
96          return None
```

- Lines 85–91: the five `vad.*` settings, passed straight through. `max_speech_duration_s` makes Silero cut a long monologue into ≤ 20 s pieces, which is fine here because the pipeline only needs *whether* there is speech, not its segmentation.
- Line 92: the ONNX model that ships inside faster-whisper, so no extra download.
- Line 93: converts **sample indices to seconds**, which is the unit used everywhere else in the module.
- Lines 94–96: any failure (missing onnxruntime, a corrupted model) returns `None` — the signal to the caller to use the fallback. **This path was never exercised in testing** (Silero is installed here), marked NOT RUN in MODULE_DOCS section 11.7.

### `_energy_segments(audio, sr, vad_cfg)` (lines 99–123)

```
99  def _energy_segments(audio, sr, vad_cfg) -> list[dict]:
101     frame = int(0.03 * sr)
102     n = len(audio) // frame
103     if n == 0:
104         return []
105     rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
106     db = 20 * np.log10(rms + 1e-12)
107     floor = float(np.percentile(db, 10))
108     threshold = max(floor + 8.0, -55.0)
109     active = db > threshold
```

- Line 101: 30 ms frames — a standard speech-analysis window.
- Lines 102–104: a file shorter than one frame has no speech by definition.
- Lines 105–106: RMS energy per frame in decibels; the `1e-12` avoids `log(0)`.
- Line 107: the 10th percentile is taken as the noise floor, so the threshold adapts to a quiet or a noisy room.
- Line 108: speech must be at least 8 dB above that floor, and never below −55 dBFS.
- Line 109: a boolean per frame.

```
110     segments: list[dict] = []
111     start = None
112     for i, flag in enumerate(active):
113         t = i * frame / sr
114         if flag and start is None:
115             start = t
116         elif not flag and start is not None:
117             segments.append({"start": start, "end": t})
118             start = None
119     if start is not None:
120         segments.append({"start": start, "end": len(audio) / sr})
122     min_len = vad_cfg["min_speech_duration_ms"] / 1000.0
123     return [s for s in segments if s["end"] - s["start"] >= min_len]
```

A simple state machine: start a segment on the first active frame, close it on the first silent frame, close an open segment at the end of the file, then drop segments shorter than `min_speech_duration_ms`. It does **not** use `min_silence_duration_ms`, so it produces many short fragments compared with Silero — acceptable for a fallback that only decides "is there speech".

### `detect_speech(audio, sr, vad_cfg)` (lines 126–130)

```
126 def detect_speech(audio, sr, vad_cfg) -> list[dict]:
127     segments = _silero_segments(audio, sr, vad_cfg)
128     if segments is None:
129         segments = _energy_segments(audio, sr, vad_cfg)
130     return segments
```

Three lines, but they define the contract: **always returns a list** (never `None`), so callers do not need a null check.

## Measurements

```
133 def total_speech_s(segments) -> float:
137     ordered = sorted((s["start"], s["end"]) for s in segments)
138     total, cur_s, cur_e = 0.0, ordered[0][0], ordered[0][1]
139     for s, e in ordered[1:]:
140         if s <= cur_e:
141             cur_e = max(cur_e, e)
142         else:
143             total += cur_e - cur_s
144             cur_s, cur_e = s, e
145     total += cur_e - cur_s
146     return total
```

The **union** of the segments, not their sum: overlapping or touching segments are merged before measuring. This matters because Silero's segments can overlap when `speech_pad_ms` is used, and because `_match_speakers` feeds it both VAD segments and diarization turns. An empty list returns `0.0` (line 135, not shown above).

```
149 def audio_duration_s(path) -> float:
152     try:
153         info = sf.info(str(path))
154         return float(info.frames) / float(info.samplerate)
155     except Exception:
156         audio, sr = load_audio(path)
157         return len(audio) / sr
```

Reads only the header when possible (fast, no decoding) and falls back to a full decode for formats soundfile cannot inspect. **Not called by the pipeline** — `process_audio` divides `len(audio) / sr` itself — it is a convenience for scripts and integrators.

```
160 def is_finite(x: float) -> bool:
161     return isinstance(x, (int, float)) and math.isfinite(x)
```

A guard against `nan`/`inf` leaking into JSON. **Dead code:** nothing calls it (issue I-10 in MODULE_DOCS).

**Summary:** reads audio files (and writes one temporary file inside `_decode_with_ffmpeg`); no network, no database, no global state. Exceptions: `FileNotFoundError`, `CalledProcessError` from ffmpeg, and whatever soundfile raises on a corrupt file.

---

<!-- walkthrough file: code_walkthrough\06_models.md -->

# `voice_labeler/models.py` (137 lines)

**Purpose:** owns the three heavy models — the diarization pipeline, the speaker-embedding model and Whisper — creating each one lazily on first use and keeping it for the life of the process. Also finds the Hugging Face token.

**Imports and why:**
- `logging`, `os`, `threading`, `time` — logging, environment variables, the lock, timing.
- `typing.Any` — the config object is passed in without importing `Config`, which avoids a circular import.

`torch`, `pyannote.audio` and `faster_whisper` are imported **inside** the methods, so importing this module (and therefore `voice_labeler`) costs nothing. That is why the 14 unit tests run in about a second without loading a single model.

**Who calls it:** `pipeline.py:87` (`ModelManager.get(self.cfg)`), and through the pipeline: `pipeline.preload`, `pipeline._diarize`, `pipeline._match_speakers` (via the embedder), `pipeline.process_audio` (via `transcribe`).

## `hf_token()` (lines 19–24)

```
19  def hf_token() -> str | None:
20      for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
21          value = os.environ.get(key)
22          if value and value.strip():
23              return value.strip()
24      return None
```

Checks three environment variable names in order and returns the first non-blank one, or `None`. `.strip()` removes the trailing newline that Windows users often copy along with the token — a real failure mode with `setx`.

The token is **never written to a file and never logged**; it is passed to `from_pretrained(token=...)` and then dropped. The same function is duplicated in `scripts/download_models.py:19-24` (a copy, not an import, so the script works before the package is importable).

## `class ModelManager` (lines 27–158)

### The singleton (lines 30–47)

```
30      _instance: "ModelManager | None" = None
31      _instance_lock = threading.Lock()
32
33      def __init__(self, cfg: Any):
34          self.cfg = cfg
35          self._lock = threading.RLock()
36          self._pipeline = None
37          self._embedding = None
38          self._whisper = None
39          self.embedding_model_name: str | None = None
40          self.load_times: dict[str, float] = {}
42      @classmethod
43      def get(cls, cfg: Any) -> "ModelManager":
44          with cls._instance_lock:
45              if cls._instance is None:
46                  cls._instance = cls(cfg)
47              return cls._instance
```

- Lines 30–31: class-level state — one instance per **process**, guarded by a class-level lock so two threads cannot both create it.
- Lines 36–38: `None` means "not loaded yet"; that is the lazy part.
- Line 39: remembers which embedding model actually loaded, because the fallback may be used.
- Line 40: seconds per model, exposed through `preload()`.
- Lines 43–47: double-checked creation. **Important side effect:** the *first* `cfg` passed wins forever. In one process, two `VoiceLabeler` objects with different configs share the models of the first one — fine for model *names*, surprising if a caller expects `stt.model` to change at run time (it will not).

### `pipeline()` — the diarizer (lines 50–84)

```
50      def pipeline(self):
51          with self._lock:
52              if self._pipeline is None:
53                  t0 = time.perf_counter()
54                  from pyannote.audio import Pipeline
56                  name = self.cfg.get("diarization.model")
57                  token = hf_token()
58                  kwargs: dict[str, Any] = {}
59                  if token:
60                      kwargs["token"] = token
61                  log.info("loading diarization pipeline %s", name)
62                  pipe = Pipeline.from_pretrained(name, **kwargs)
```

- Line 51: the re-entrant lock means a second thread waits rather than loading a second copy (which would double the RAM).
- Line 54: pyannote is imported here, at first use.
- Lines 58–60: the token is only passed when it exists, so an already-cached model works with no token at all.

```
64                  overrides: dict[str, dict] = {}
65                  if self.cfg.get("diarization.clustering_threshold") is not None:
66                      overrides.setdefault("clustering", {})["threshold"] = float(...)
69                  if self.cfg.get("diarization.min_duration_off") is not None:
70                      overrides.setdefault("segmentation", {})["min_duration_off"] = float(...)
73                  if overrides:
75                      pipe.instantiate(overrides)
```

- Lines 65–72: the two optional overrides. `None` in the config means "leave pyannote's own default alone" — that is why the check is `is not None` and not a truthiness test (0.0 is a legal threshold).
- Line 75: `instantiate()` applies them. This API was verified with `scripts/probe_api.py` before being used, because pyannote's parameter system changed between versions.

```
76                  device = self.cfg.get("diarization.device", "cpu")
77                  if device != "cpu":
78                      import torch
80                      pipe.to(torch.device(device))
81                  self._pipeline = pipe
82                  self.load_times["diarization"] = time.perf_counter() - t0
83                  log.info("diarization pipeline ready in %.1fs", ...)
84              return self._pipeline
```

- Lines 76–80: torch is only imported when a non-CPU device is requested. On this laptop `device: cpu`, so this branch never runs (**NOT RUN** for CUDA).
- Lines 81–83: cache and record. **Measured load time: 18.5–21.1 s cold, in-process.**

**Exceptions:** `Pipeline.from_pretrained` raises on a missing licence/token (401/403), no network with an empty cache, or a disk error. None of these are caught here — they surface as `StageError("diarization", ...)` in the pipeline, which is what the failure guide keys on.

### `embedding_inference()` — the voiceprint model (lines 87–116)

```
87      def embedding_inference(self):
88          with self._lock:
89              if self._embedding is None:
90                  import torch
91                  from pyannote.audio import Inference, Model
93                  t0 = time.perf_counter()
94                  token = hf_token()
95                  primary = self.cfg.get("embedding.model")
96                  fallback = self.cfg.get("embedding.fallback_model", "pyannote/embedding")
97                  model = None
98                  for name in (primary, fallback):
99                      try:
100                         log.info("loading speaker-embedding model %s", name)
101                         model = Model.from_pretrained(name, token=token) if token else Model.from_pretrained(name)
102                         self.embedding_model_name = name
103                         break
104                     except Exception as exc:  # noqa: BLE001
105                         log.warning("embedding model %s failed to load: %s", name, exc)
106                 if model is None:
107                     raise RuntimeError("no speaker-embedding model could be loaded")
```

- Lines 98–105: try the configured model, then the fallback, logging each failure. The broad catch is intentional: the failure could be a network error, a missing file or an incompatible checkpoint.
- Line 102: records **which** model won, so the `enroll` result can report it (real output: `"embedding_model": "pyannote/wespeaker-voxceleb-resnet34-LM"`).
- Lines 106–107: both failing is a hard error, with a message the failure guide quotes.

```
108                 device = torch.device(self.cfg.get("embedding.device", "cpu"))
109                 self._embedding = Inference(model, window="whole", device=device)
110                 self.load_times["embedding"] = time.perf_counter() - t0
```

- Line 109: `window="whole"` makes pyannote average over the **entire** crop instead of sliding a window — exactly what we want for a segment-level voiceprint.

**Known risk (issue I-11):** if the fallback model has a different output dimension, stored voiceprints become incompatible and every match is skipped with a warning (`matcher.py:54-56`). Nothing checks for that.

**Measured load time: 0.7–1.3 s.**

### `whisper()` (lines 119–137)

```
119     def whisper(self):
120         with self._lock:
121             if self._whisper is None:
122                 from faster_whisper import WhisperModel
124                 t0 = time.perf_counter()
125                 name = self.cfg.get("stt.model")
127                 kwargs: dict[str, Any] = {
128                     "device": self.cfg.get("stt.device", "cpu"),
129                     "compute_type": self.cfg.get("stt.compute_type", "int8"),
130                 }
131                 download_root = self.cfg.get("stt.download_root")
132                 if download_root:
133                     kwargs["download_root"] = download_root
134                 self._whisper = WhisperModel(name, **kwargs)
135                 self.load_times["whisper"] = time.perf_counter() - t0
137             return self._whisper
```

`WhisperModel("small", device="cpu", compute_type="int8")` — the int8 quantisation is what makes Whisper usable on this CPU. `download_root` is optional (only passed when set), which lets a deployment keep the 0.9 GB of model files on another disk. **Measured load time: 2.1–2.9 s.**

### `preload()` (lines 139–143)

```
139     def preload(self) -> dict[str, float]:
140         self.pipeline()
141         self.embedding_inference()
142         self.whisper()
143         return dict(self.load_times)
```

Loads all three in a fixed order and returns a copy of the timings. Used by `run_eval.py:141` (real output: `{'diarization': 17.7, 'embedding': 0.5, 'whisper': 1.9}` on a warm cache) and available as `python -m voice_labeler preload`.

### `release()` (lines 145–158)

```
145     def release(self) -> None:
146         with self._lock:
147             self._pipeline = None
148             self._embedding = None
149             self._whisper = None
151             try:
152                 import gc
153                 import torch
155                 gc.collect()
156                 torch.cuda.empty_cache() if torch.cuda.is_available() else None
157             except Exception:
158                 pass
```

Drops the references and asks Python to collect, so ~2.3 GB can be reclaimed. Line 156 is a conditional expression used as a statement — legal but odd, and pointless on a CPU-only machine. **Dead code: nothing calls it** (issue I-10). The `except: pass` hides any error during collection.

**Summary of side effects:** downloads model files into the Hugging Face cache on first use, allocates several GB of RAM, reads five environment variables (three token names). **Global state:** the singleton instance and the cached models. **No files are written** by this module other than what the libraries cache.

---

<!-- walkthrough file: code_walkthrough\07_embeddings.md -->

# `voice_labeler/embeddings.py` (70 lines)

**Purpose:** turn the diarizer's turns into **one voiceprint per speaker** — the spec's rule "combine all segments of one speaker in the file into one embedding". It also embeds a whole enrolment clip in one call.

**Imports and why:**
- `logging` — warnings when a segment fails.
- `numpy` — the arrays.
- `.db.merge_embeddings, normalize` — the shared vector maths (so normalisation is identical everywhere).

`pyannote.core.Segment` is imported inside `_embed_segment`, keeping the module import light.

**Who calls it:** `pipeline.py:88` creates a `SpeakerEmbedder`; `pipeline.enroll` calls `embed_whole` (line 138); `pipeline._match_speakers` calls `embed_speaker` (line 291); `pipeline._estimate_speaker_count` calls the private `_embed_segment` (line 367 — issue I-4).

## `turn_overlaps(turn, others, min_overlap_s)` (lines 20–26)

```
20  def turn_overlaps(turn, others, min_overlap_s) -> bool:
21      s, e = turn
22      for os_, oe in others:
23          overlap = min(e, oe) - max(s, os_)
24          if overlap >= min_overlap_s:
25              return True
26      return False
```

The standard interval-overlap formula: the overlap of `[s, e]` and `[os_, oe]` is `min(ends) − max(starts)`, and it is negative when they do not touch. Returns as soon as one overlap reaches the minimum. `min_overlap_s` exists so that a few milliseconds of diarizer jitter do not disqualify a segment.

## `class SpeakerEmbedder` (lines 29–84)

```
29  class SpeakerEmbedder:
30      def __init__(self, cfg, models):
31          self.cfg = cfg
32          self.models = models
33          self._dim: int | None = None
```

- Line 32: the `ModelManager` is injected rather than created, so the models are shared with the rest of the process.
- Line 33: remembers the embedding dimension after the first segment, so a mixed-model situation is detected (lines 68–72).

### `_embed_segment(file, start, end)` (lines 35–43)

```
35      def _embed_segment(self, file, start: float, end: float) -> np.ndarray:
36          from pyannote.core import Segment
38          inference = self.models.embedding_inference()
39          result = inference.crop(file, Segment(start, end))
41          vec = result[0] if isinstance(result, tuple) else result
42          arr = np.asarray(vec, dtype=np.float32).ravel()
43          return arr
```

- Line 39: `crop` asks pyannote for exactly that time range of the in-memory waveform — no audio is written to disk.
- Line 41: pyannote versions differ; some return `(embedding, duration)`, others just the embedding. This one line absorbs both, and `scripts/probe_api.py:51-55` confirmed the installed version returns a plain array with a norm around 2.4.
- Line 42: flattened float32, **not** normalised here — normalisation happens where the vector is used (line 73), so a caller can still see the raw norm.

### `embed_speaker(file, segments, all_segments)` (lines 45–77)

```
45      def embed_speaker(self, file, segments, all_segments) -> tuple[np.ndarray | None, float]:
50          min_len = float(self.cfg.get("embedding.min_segment_s", 0.25))
51          overlap_min = float(self.cfg.get("utterances.overlap_min_s", 0.3))
52          vectors: list[np.ndarray] = []
53          weights: list[float] = []
54          for start, end in segments:
55              dur = end - start
56              if dur < min_len:
57                  continue
58              others = [(s, e) for (s, e) in all_segments if not (abs(s - start) < 1e-6 and abs(e - end) < 1e-6)]
59              if turn_overlaps((start, end), others, overlap_min):
60                  continue
```

- Line 56: segments shorter than 0.25 s give meaningless voiceprints, so they are skipped.
- Line 58: "everyone except me" — the current segment is removed from the comparison list by exact time equality (hence the `1e-6` tolerance for float comparison). **Fragile:** if the same speaker has two turns with *identical* start and end times (impossible in practice), both would be excluded.
- Lines 59–60: **segments where someone else is also talking are skipped entirely**, because mixed speech would pollute the voiceprint. This is why `total_speech_s` in the output can be smaller than the diarizer's total.

```
61              try:
62                  vec = self._embed_segment(file, start, end)
63              except Exception as exc:  # noqa: BLE001
64                  log.warning("embedding failed for segment %.2f-%.2f: %s", start, end, exc)
65                  continue
66              if vec.size == 0:
67                  continue
68              if self._dim is None:
69                  self._dim = vec.size
70              elif vec.size != self._dim:
71                  log.warning("embedding dim mismatch (%d != %d), skipped", vec.size, self._dim)
72                  continue
73              vectors.append(normalize(vec))
74              weights.append(dur)
75          if not vectors:
76              return None, 0.0
77          return merge_embeddings(vectors, weights), float(sum(weights))
```

- Lines 61–65: one bad segment does not abort the speaker; it is logged and skipped.
- Lines 66–72: dimension consistency. The check is per `SpeakerEmbedder` instance, not against the database — a mismatch with *stored* prints is caught later in `matcher._scores`.
- Lines 73–74: each vector is normalised and weighted by its duration, so longer segments count more.
- Lines 75–76: **no usable segment** → `(None, 0.0)`. The matcher turns a `None` embedding into an "unknown" speaker with score 0.0 (`matcher.py:77-78`).
- Line 77: the duration-weighted average (MODULE_DOCS section 8.5) and the number of seconds actually used.

**Measured:** on the 40 s local-TTS file the whole matching stage, including these embeddings, took 2.1–4.5 s.

### `embed_whole(file)` (lines 79–84)

```
79      def embed_whole(self, file) -> np.ndarray:
81          inference = self.models.embedding_inference()
82          result = inference(file)
83          vec = result[0] if isinstance(result, tuple) else result
84          return normalize(np.asarray(vec, dtype=np.float32).ravel())
```

Embeds the entire array in one call and normalises. Used only by `enroll`, and the caller has already cropped the clip to its speech regions (`pipeline._crop_to_speech`), so silence does not dilute the voiceprint.

**Edge cases handled:** no segments, zero-length segments, an embedding failure on one segment, a dimension change mid-file.
**Edge cases not handled:** an embedding that contains `nan` (it would poison the centroid — never observed), and a `file` that is not the pyannote dict format (would raise from pyannote, caught by the per-segment `try`).
**What it writes:** nothing. **Exceptions:** only what pyannote raises outside the per-segment `try` (that is, from `embedding_inference()` itself on the first call).

---

<!-- walkthrough file: code_walkthrough\08_matcher.md -->

# `voice_labeler/matcher.py` (126 lines)

**Purpose:** the decision layer. Given one speaker's voiceprint and how much speech it represents, decide: `identified` (give the name), `uncertain` (give no name, only a guess), or `unknown` (a stranger, with a persistent id). It also implements the optional adaptive voiceprint update.

**Imports and why:**
- `logging`, `numpy`, `.db.VoiceStore`, `.db.normalize`.

**Who calls it:** `pipeline.py:89` creates it; `pipeline._match_speakers` calls `match` (line 294) and `maybe_adapt` (line 296); `tests/test_unit.py` tests the bands directly.

## `display_label(name, relation)` (lines 25–32)

```
25  def display_label(name: str, relation: str) -> str:
26      name = (name or "").strip()
27      relation = (relation or "").strip()
28      if not name:
29          return "unknown"
30      if not relation or relation.lower() == "self":
31          return name
32      return f"{name} ({relation})"
```

This one function defines what a human reads everywhere: in the transcript, in `list-people`, in the `enroll`/`rename` results and in the TTS read-back.

- Lines 26–27: `(x or "")` tolerates `None`; `.strip()` removes stray spaces from CLI input.
- Lines 28–29: no name → the literal `"unknown"`, so a caller can never render an empty label.
- Lines 30–31: `"self"` is special-cased so the patient's own label is just `"ami"`, not `"ami (self)"`. This is a presentation rule, and the prompt explicitly asked for it.
- Line 32: everything else becomes `"nik (friend of ami)"` — the exact format the prompt asked for.

**Tested:** `tests/test_unit.py:83-86` asserts all three branches.

## `class Matcher`

```
35  class Matcher:
36      def __init__(self, cfg, store: VoiceStore):
37          self.cfg = cfg
38          self.store = store
```

Holds the config (thresholds are read on every call, so a test can change them at run time — `test_unit.py:100` does exactly that) and the database.

### `_person_label(person)` (lines 41–46)

```
41      def _person_label(self, person: dict | None) -> str | None:
42          if not person:
43              return None
44          if person["kind"] == "unknown":
45              return person["name"] or None
46          return display_label(person["name"], person["relation"])
```

The label for `best_guess`. An unknown voice is shown by its raw name (`unknown_voice_1`), a known person by the full `display_label`.

### `_scores(embedding)` (lines 48–59)

```
48      def _scores(self, embedding: np.ndarray) -> list[tuple[str, float, dict]]:
49          scores: list[tuple[str, float, dict]] = []
50          for person_id, centroid in self.store.centroids().items():
51              person = self.store.get_person(person_id)
52              if not person:
53                  continue
54              if centroid.size != embedding.size:
55                  log.warning("skip %s: dimension mismatch %d vs %d", person_id, centroid.size, embedding.size)
56                  continue
57              scores.append((person_id, float(np.dot(normalize(embedding), centroid)), person))
58          scores.sort(key=lambda x: x[1], reverse=True)
59          return scores
```

- Line 50: `centroids()` loads and averages **all** voiceprints — one database read per person per call. At this scale (a handful of people) it is microseconds; with thousands of people it would be the bottleneck.
- Line 51: a second query for the person row. `centroids()` already knows the ids, so this could be one join; the cost is negligible but it is worth knowing.
- Lines 54–56: a dimension mismatch (a different embedding model) is skipped with a warning rather than crashing — the speaker will simply score 0 against that person.
- Line 57: the dot product of two unit vectors is the cosine similarity. `normalize` on the argument is redundant (embeddings arrive normalised) but harmless and defensive.
- Line 58: sorted best first, so `known[0]` below is the best known person.

### `match(embedding, speech_s)` (lines 62–129)

```
62      def match(self, embedding: np.ndarray | None, speech_s: float) -> dict:
63          identified_thr = float(self.cfg.get("matching.identified_threshold"))
64          uncertain_thr = float(self.cfg.get("matching.uncertain_threshold"))
65          min_speech = float(self.cfg.get("matching.min_speech_s"))
66          reuse_thr = float(self.cfg.get("matching.unknown_reuse_threshold"))
```

All four thresholds are read fresh on every call. If a config key is missing, `float(None)` would raise `TypeError` — impossible in practice because `DEFAULTS` always supplies them, but worth knowing.

```
68          result = {
69              "person_id": None, "name": "", "relation": "", "display_label": "unknown",
70              "status": "unknown", "match_score": 0.0, "best_guess": None,
71          }
72          if embedding is None:
73              return result
```

- Lines 68–71: the default result is "unknown", so every early return is already safe.
- Lines 72–73: a speaker with no usable segments (all overlapped or too short) becomes "unknown" with score 0. **Note:** it never becomes `unknown_voice_N`, because there is no voiceprint to store — the transcript will show `"unknown"` for that speaker.

```
80          scores = self._scores(embedding)
81          known = [(pid, s, p) for pid, s, p in scores if p["kind"] == "known"]
82          unknowns = [(pid, s, p) for pid, s, p in scores if p["kind"] == "unknown"]
83          best_pid, best_score, best_person = known[0] if known else (None, 0.0, None)
85          result["match_score"] = round(float(best_score), 4)
```

- Lines 81–82: the split that matters. **Only known people can be named**; unknown voices are only candidates for *reuse*.
- Line 83: the best known person, or an empty triple when nobody is enrolled yet.
- Line 85: the score is always reported, even when the outcome is "unknown", so the integrator can see how close it was.

```
87          if speech_s < min_speech:
88              result["status"] = "uncertain"
89              result["best_guess"] = self._person_label(best_person) if best_person else None
90              return result
```

The **short-speech rule**, checked first so that nothing can override it: less than 3 s of speech is always `uncertain`, even with a perfect score. `person_id` stays `None`, so no name is shown. Tested in `test_unit.py:112-119` with a perfect match and 1.2 s of speech.

```
92          if best_person is not None and best_score >= identified_thr:
93              result.update(person_id=best_pid, name=..., relation=..., display_label=..., status="identified", best_guess=None)
101             return result
```

The identified band: name, id and the full display label, and `best_guess` cleared because the guess is now a fact.

```
103         if best_person is not None and best_score >= uncertain_thr:
104             result["status"] = "uncertain"
105             result["best_guess"] = self._person_label(best_person)
106             return result
```

The middle band: **no name, no person_id**, only `best_guess`. This is the design decision described in MODULE_DOCS section 10. Tested in `test_unit.py:99-109` (cosine 0.64 with thresholds 0.7/0.4 → `uncertain`, `name == ""`, `best_guess == "ami"`).

```
108         if unknowns and unknowns[0][1] >= reuse_thr:
109             pid, score, person = unknowns[0]
111             log.info("unknown voice matches stored %s (%.3f)", person["name"], score)
112             self.store.add_voiceprint(pid, embedding, source="process")
113             result.update(person_id=pid, name=person["name"], relation="", display_label=person["name"], status="unknown")
120             result["match_score"] = round(float(score), 4)
121             return result
```

- Line 108: a stranger who sounds like a stranger we already stored keeps the same id, so "the man who came on Monday" stays `unknown_voice_1` on Wednesday. The `reuse_thr` (0.45) is deliberately above `identified_thr` (0.42), so a voice can never be both "close enough to reuse an unknown id" and "close enough to be a known person".
- Line 112: **adds another voiceprint every time** — issue I-8: the centroid drifts toward recent recordings and the table grows.
- Lines 113–119: the result names the unknown voice and clears any previous fields. Note `match_score` is overwritten at line 120 with the unknown-to-unknown score, so the reported number is the reuse similarity, not the best known-person score.

```
123         index = self.store.next_unknown_index()
124         name = f"unknown_voice_{index}"
125         pid = self.store.add_person(name=name, relation="", kind="unknown", person_id=f"p_{name}")
126         self.store.add_voiceprint(pid, embedding, source="process")
128         result.update(person_id=pid, name=name, relation="", display_label=name, status="unknown")
129         return result
```

A genuinely new stranger: allocate the next number, create a `persons` row of kind `unknown` with a readable id, store the voiceprint, and return it with `status: "unknown"` (so no caller treats it as a name). `match_score` stays at the best known-person score (line 85), which for a real stranger is low — that is the number that tells the integrator how far from everyone they are.

**Tested:** `test_unit.py:122-132` — first stranger gets `unknown_voice_1`, a similar voice reuses that id, a very different one gets `unknown_voice_2`.

### `maybe_adapt(person_id, score, embedding)` (lines 132–149)

```
132     def maybe_adapt(self, person_id, score, embedding) -> bool:
134         if not self.cfg.get("adaptive_voiceprint.enabled", False):
135             return False
136         if embedding is None or person_id is None:
137             return False
138         min_score = float(self.cfg.get("adaptive_voiceprint.min_score"))
139         max_prints = int(self.cfg.get("adaptive_voiceprint.max_prints_per_person"))
140         person = self.store.get_person(person_id)
141         if not person or person["kind"] != "known":
142             return False
143         if score < min_score:
144             return False
145         if self.store.count_voiceprints(person_id) >= max_prints:
146             return False
147         self.store.add_voiceprint(person_id, embedding, source="adaptive", quality=score)
149         return True
```

Five guards before anything is written: the feature switch (off by default), a real embedding and a person, the person must be **known** (never train on an unknown voice), the score must be at least 0.90, and the person must not already have 5 prints. Only then is the voiceprint stored with `quality` = the score, so an operator can tell an adaptive print from an enrolment one by its `source` and `quality` columns.

**Why it is off by default:** a wrong match at 0.95 would reinforce itself, and there is no way to remove a single bad print through the CLI. Turning it on is a deliberate choice for a deployment with many confident recordings.

**Tested:** `test_unit.py:135-143` — disabled → False; enabled but score 0.50 → False; enabled and 0.99 → True, and the print count goes from 1 to 2.

**Side effects:** reads and writes the database; writes log lines. **Exceptions:** whatever SQLite raises. **Global state:** none.

---

<!-- walkthrough file: code_walkthrough\09_stt.md -->

# `voice_labeler/stt.py` (31 lines)

**Purpose:** one function that runs faster-whisper and returns the words with timestamps. Kept deliberately thin so that swapping the transcription engine means rewriting one function.

**Imports and why:** `logging` (module logger), `numpy` (the type of the audio argument). `faster_whisper` itself is not imported here — the model object is passed in already loaded by `ModelManager.whisper()`.

**Who calls it:** `pipeline.py:225` inside the `stt` stage; `pipeline` catches any exception from it and records a non-fatal error.

```
11  def transcribe(model, audio: np.ndarray, cfg) -> dict:
12      """Return {"words": [...], "text": str, "language": str}."""
13      language = cfg.get("stt.language")
14      segments, info = model.transcribe(
15          audio,
16          beam_size=int(cfg.get("stt.beam_size", 5)),
17          language=language,
18          word_timestamps=bool(cfg.get("stt.word_timestamps", True)),
19          vad_filter=bool(cfg.get("stt.vad_filter", False)),
20          condition_on_previous_text=bool(cfg.get("stt.condition_on_previous_text", False)),
21      )
```

- Line 13: `None` means auto-detect; a string such as `"en"` forces the language. Forcing a wrong language is one of the worst things you can do to Whisper's output, which is why the default is auto.
- Line 14: `model.transcribe` is a **generator-based** API — the call returns almost immediately, and the actual work happens while iterating `segments` at line 24. This is why the timing around `transcribe()` in the pipeline is accurate.
- Line 16: `beam_size=5` is Whisper's default and a good speed/accuracy compromise on CPU.
- Line 18: `word_timestamps=True` is **required** for this module: sentence building needs per-word times to assign speakers. Turning it off would put every word of a segment at the segment's start.
- Line 19: `vad_filter=False` because the module already ran its own VAD; running Whisper's too would trim the audio twice and could lose short words at the edges.
- Line 20: `condition_on_previous_text=False` stops Whisper from carrying a wrong guess forward through the whole file — the usual cause of repeated hallucinated sentences.

```
22      words: list[dict] = []
23      texts: list[str] = []
24      for seg in segments:  # generator: this is where the work happens
25          texts.append(seg.text)
26          for w in seg.words or []:
27              if w.word is None:
28                  continue
29              words.append({"start": float(w.start), "end": float(w.end), "word": w.word})
```

- Line 24: iterating here is the expensive part — 17.9–19.7 s for the 40 s test file.
- Line 25: the segment text is kept only for the whole-file text; the per-sentence text is rebuilt from words later (`utterances._join_words`).
- Line 26: `seg.words or []` guards against a segment without words (possible when `word_timestamps` is off or on silence).
- Lines 27–28: `w.word is None` happens at the edges of a segment; skipping keeps the list clean.
- Line 29: converted to plain floats and a dict, so nothing downstream depends on faster-whisper's objects.

```
30      log.info("stt: %d words, language=%s", len(words), getattr(info, "language", "?"))
31      return {
32          "words": words,
33          "text": "".join(texts).strip(),
34          "language": getattr(info, "language", None),
35          "language_probability": float(getattr(info, "language_probability", 0.0) or 0.0),
36      }
```

- Line 30: the log line quoted in the failure guide (`stt: 97 words, language=en`).
- Line 33: `"".join` without a space is correct here because Whisper's segment texts already start with a space.
- Lines 34–35: `getattr` with defaults keeps the function working if a future faster-whisper version renames these fields.

**Side effects:** CPU and RAM only; nothing is written. **Exceptions:** any faster-whisper error (missing model file, out-of-memory, unsupported compute type) propagates to the caller, which treats it as a non-fatal stage error.

**What is missing:** no language allow-list, no per-segment confidence, no handling of audio longer than Whisper's 30 s window (faster-whisper chunks internally, so this is fine, but it means the timestamps of a very long file come back in one long list).

---

<!-- walkthrough file: code_walkthrough\10_utterances.md -->

# `voice_labeler/utterances.py` (99 lines)

**Purpose:** the join between speech-to-text and diarization. It gives every Whisper word the speaker who was talking at that moment, groups consecutive words into sentences, and flags sentences where two people spoke at once.

**Imports and why:** `bisect` (fast lookup of the turn containing a time), `re` (sentence-end detection). No numpy, no models — this file is pure logic, which is why it can be unit-tested in milliseconds.

**Who calls it:** `pipeline.py:247` (`build_utterances`); `tests/test_unit.py:147-172` (`speaker_at`, `build_utterances`).

```
14  SENTENCE_END = re.compile(r"[.!?…]['\")]?\s*$")
```

Matches a word that ends a sentence: a full stop, `!`, `?` or an ellipsis, optionally followed by a closing quote or bracket, then only whitespace. Compiled once at import, because it is tested for every word.

## `turns_from_annotation(annotation)` (lines 17–20)

```
17  def turns_from_annotation(annotation) -> list[tuple[float, float, str]]:
18      turns = [(float(seg.start), float(seg.end), str(label)) for seg, _, label in annotation.itertracks(yield_label=True)]
19      turns.sort(key=lambda t: (t[0], t[1]))
20      return turns
```

Converts a pyannote annotation into plain `(start, end, label)` tuples sorted by time, which is the only format the rest of this module (and the returned JSON) understands. The sort matters because `speaker_at` does a binary search that assumes ordered starts.

## `speaker_at(turns, t)` (lines 23–34)

```
23  def speaker_at(turns: list[tuple[float, float, str]], t: float) -> str | None:
25      if not turns:
26          return None
27      starts = [s for s, _, _ in turns]
28      idx = bisect.bisect_right(starts, t) - 1
30      for j in range(max(0, idx - 3), idx + 1):
31          s, e, label = turns[j]
32          if s <= t <= e:
33              return label
34      return None
```

- Lines 27–28: binary search for the last turn that starts at or before `t`. `bisect_right(...) - 1` gives that index; `-1` means `t` is before every turn.
- Lines 30–33: check that turn and up to three earlier ones, returning the first that actually contains `t`.
- Line 34: no containing turn → `None`, which the caller turns into `nearest_speaker` or `"UNKNOWN"`.

**Why walk back three?** With exclusive diarization, turns are disjoint, so the containing turn is normally `idx` itself. The walk-back covers the case of *regular* diarization (passed as a fallback), where a long turn can be preceded by several short overlapping ones. **Fragile (issue I-13):** three is a magic number; a file with many short turns could still miss.

**Tested:** `test_unit.py:147-151` — inside A, inside B, and in the gap between them (returns `None`).

## `nearest_speaker(turns, t)` (lines 37–45)

```
37  def nearest_speaker(turns, t) -> str | None:
39      if not turns:
40          return None
41      best, best_d = None, float("inf")
42      for s, e, label in turns:
43          d = 0.0 if s <= t <= e else min(abs(t - s), abs(t - e))
44          if d < best_d:
45              best, best_d = label, d
46      return best
```

A linear scan for the closest turn: distance 0 if `t` is inside, otherwise the gap to the nearer edge. This is the last resort so that no word is ever left without a speaker — a word that falls in a diarizer gap is given to the person talking just before or after it, which is almost always right.

## `_join_words(words)` (lines 48–50)

```
48  def _join_words(words: list[dict]) -> str:
49      text = "".join(w["word"] for w in words)
50      return re.sub(r"\s+", " ", text).strip()
```

Whisper's words include their leading space (`" hello"`), so a plain join reproduces the text. The `re.sub` collapses any double spaces that arise when a word was dropped, and `strip` removes the leading space of the first word.

## `build_utterances(words, exclusive_turns, regular_turns, speaker_status, cfg)` (lines 53–115)

```
53  def build_utterances(words, exclusive_turns, regular_turns, speaker_status, cfg) -> list[dict]:
60      max_gap = float(cfg.get("utterances.max_gap_s", 0.6))
61      break_sentence = bool(cfg.get("utterances.break_on_sentence_end", True))
62      overlap_min = float(cfg.get("utterances.overlap_min_s", 0.3))
```

Three settings: the pause that starts a new sentence, whether to also break at punctuation, and how much simultaneous speech counts as overlap.

### Step 1 — assign a speaker to every word (lines 64–68)

```
65      for w in words:
66          mid = 0.5 * (w["start"] + w["end"])
67          label = speaker_at(exclusive_turns, mid) or speaker_at(regular_turns, mid) or nearest_speaker(exclusive_turns, mid)
68          w["speaker"] = label or "UNKNOWN"
```

- Line 66: the **midpoint** of the word is used, not its start, because a word that begins just before a speaker change usually belongs to the new speaker.
- Line 67: three fallbacks in order — exclusive turns (authoritative), then regular turns, then the nearest turn of any kind. The `or` chain works because every function returns a non-empty string or `None`.
- Line 68: `"UNKNOWN"` is the last resort; it becomes a speaker key that matches nothing in `speaker_status`, so its sentences get `display_label: "unknown"`.

**Side effect:** the words list is modified in place (`w["speaker"]`), which is why the caller must not reuse it.

### Step 2 — group consecutive words (lines 70–87)

```
71      groups: list[list[dict]] = []
72      current: list[dict] = []
73      for w in words:
74          if not current:
75              current = [w]
76              continue
77          prev = current[-1]
78          gap = w["start"] - prev["end"]
79          same = w["speaker"] == current[0]["speaker"]
80          sentence_break = break_sentence and SENTENCE_END.search(prev["word"].strip())
81          if same and gap <= max_gap and not (sentence_break and gap > 0.15):
82              current.append(w)
83          else:
84              groups.append(current)
85              current = [w]
86      if current:
87          groups.append(current)
```

- Lines 74–76: the first word opens a group.
- Line 78: the gap between the previous word's end and this word's start — negative if they overlap.
- Line 79: a change of speaker always closes the group.
- Line 80: whether the previous word ended a sentence.
- Line 81: a word joins the current group only if the speaker is the same, the pause is at most `max_gap`, **and** it is not a new sentence after a noticeable pause (> 0.15 s, hard-coded). The 0.15 s is a deliberate small threshold: "Mr. Smith" or "2.5" stays together, while two sentences 0.5 s apart are split.
- Lines 83–87: otherwise close the current group and start a new one; the trailing group is appended after the loop.

### Step 3 — build the output objects (lines 89–115)

```
89      utterances: list[dict] = []
90      for idx, group in enumerate(groups, start=1):
91          start = round(group[0]["start"], 3)
92          end = round(group[-1]["end"], 3)
93          key = group[0]["speaker"]
94          info = speaker_status.get(key, {})
95          overlap = False
96          for os_, oe, other in regular_turns:
97              if other == key:
98                  continue
99              if min(end, oe) - max(start, os_) >= overlap_min:
100                 overlap = True
101                 break
102         utterances.append({...})
```

- Lines 91–92: the sentence spans its first word's start to its last word's end. **This is why sentence ends are 0.5–0.8 s early** compared with the true speech: the last word's end is not the end of the utterance's audio.
- Line 93: the whole group shares one speaker, by construction.
- Line 94: `{}` if the key is `"UNKNOWN"` or a speaker that failed to match, so `.get` at lines 108–111 yields `None`/`"unknown"` instead of crashing.
- Lines 96–101: overlap detection uses the **regular** (non-exclusive) turns, because those keep simultaneous speakers as separate tracks. Any other speaker overlapping by at least `overlap_min` sets the flag. Note that an overlap with a speaker whose label is `"UNKNOWN"` still counts.

```
102         utterances.append({
104             "id": idx, "start": start, "end": end, "speaker_key": key,
108             "person_id": info.get("person_id"),
109             "display_label": info.get("display_label", "unknown"),
110             "text": _join_words(group),
111             "label_confidence": float(info.get("match_score", 0.0)),
112             "overlap": overlap,
113         })
```

Exactly the nine fields of the contract in MODULE_DOCS section 3.2. `label_confidence` is a copy of the speaker's `match_score` — it is **not** a per-sentence confidence, which is why every sentence of the same speaker shows the same number. That is a deliberate simplification but can mislead a caller who expects sentence-level certainty (worth noting for the integrator).

**Return:** a list of dicts, ids 1..n in time order. **Reads:** only its arguments. **Writes:** nothing (except the in-place `speaker` key on the words).

**Edge cases handled:** no words (empty list), no turns (`speaker_at` returns `None`, so every word becomes `"UNKNOWN"`), a word in a diarizer gap (nearest speaker), a speaker with no entry in `speaker_status`.
**Not handled:** a word that spans a speaker change is given entirely to one speaker (inevitable at word granularity); punctuation-only "words" from Whisper would count as words.

**Tested:** `test_unit.py:154-172` builds two sentences from three words with an overlap, and checks grouping, text, labels, ids and the overlap flag.

---

<!-- walkthrough file: code_walkthrough\11_pipeline.md -->

# `voice_labeler/pipeline.py` (555 lines)

**Purpose:** the orchestrator. One class, `VoiceLabeler`, which owns the config, the database, the models, the embedder and the matcher, and exposes the module's public API: `enroll`, `process_audio`, `render_transcript`, `rename_person`, `delete_person`, `list_people`, `calibrate`, `preload`.

**Imports and why:**
- `json` — writing the transcript.
- `logging` — the module logger and its two handlers.
- `threading` — the `threading.Event` type used for cancellation.
- `time` — `perf_counter` for the per-stage timings.
- `datetime`, `timezone` — UTC timestamps and the local-time output file name.
- `Path` — file paths.
- `typing.Any` — the audio dict.
- `numpy` — the audio arrays and the calibrate maths.
- The module's own helpers: `audio`, `Config`, `VoiceStore`/`normalize`, `SpeakerEmbedder`, `Matcher`/`display_label`, `ModelManager`, `transcribe`, `build_utterances`/`turns_from_annotation`.

`torch` is imported inside `_audio_dict` (line 106) so that importing the module stays cheap.

**Who calls it:** `cli.py` (every command), `tests/test_integration.py`, `tests/run_eval.py`, `scripts/quick_process.py`.

## Constants and exceptions (lines 40–58)

```
40  VERSION = "0.1"
41  MODULE = "voice_labeler"
44  class CancelledError(RuntimeError):
45      """Raised when a caller cancels processing between stages."""
48  class StageError(RuntimeError):
51      def __init__(self, stage: str, cause: Exception):
52          super().__init__(f"stage '{stage}' failed: {cause!r}")
53          self.stage = stage
54          self.cause = cause
```

- Lines 40–41: the two strings that appear in every transcript (`"module"`, `"version"`). `VERSION` is also re-exported by `__init__.py`.
- Lines 44–45: a dedicated exception so a caller can tell "the user stopped it" from "it broke" — the CLI turns it into exit code 130.
- Lines 48–54: carries the stage name and the original exception. `{cause!r}` puts the exception **type** in the message, which is what makes `error: stage 'diarization' failed: ConnectionError(...)` recognisable in the failure guide.

```
57  def _now_iso() -> str:
58      return datetime.now(timezone.utc).isoformat(timespec="seconds")
```

UTC ISO-8601. **Dead code:** nothing calls it (the database has its own `utcnow()`).

## `_setup_logging(cfg)` (lines 61–79)

```
61  def _setup_logging(cfg: Config) -> None:
62      level = getattr(logging, str(cfg.get("logging.level", "INFO")).upper(), logging.INFO)
63      root = logging.getLogger("voice_labeler")
64      if root.handlers:
65          root.setLevel(level)
66          return
68      fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
69      stream = logging.StreamHandler()
70      stream.setFormatter(fmt)
71      root.addHandler(stream)
72      log_file = cfg.get("logging.file")
73      if log_file:
74          try:
75              fh = logging.FileHandler(cfg.path("logging.file"), encoding="utf-8")
76              fh.setFormatter(fmt)
77              root.addHandler(fh)
78          except OSError as exc:
79              root.warning("cannot open log file: %s", exc)
```

- Line 62: an unknown level name falls back to `INFO` instead of raising.
- Lines 64–66: **idempotent** — the second `VoiceLabeler` in a process does not add a second handler (which would duplicate every line). It only updates the level.
- Line 68: `%(asctime)s` with a `%H:%M:%S` format, so log lines look like `22:21:28 INFO    voice_labeler: ...`.
- Lines 69–71: console output, which is how the CLI shows progress.
- Lines 73–79: the file handler, wrapped so that a bad path is a warning rather than a crash. **Issue I-7:** the warning goes only to the console; the caller is never told that logging to file is off.

## `class VoiceLabeler`

### `__init__` (lines 83–91)

```
83  def __init__(self, config_path: str | Path | None = None):
84      self.cfg = Config.load(config_path)
85      _setup_logging(self.cfg)
86      self.store = VoiceStore(self.cfg.path("storage.db_path"))
87      self.models = ModelManager.get(self.cfg)
88      self.embedder = SpeakerEmbedder(self.cfg, self.models)
89      self.matcher = Matcher(self.cfg, self.store)
90      self.last_json_path: Path | None = None
91      log.info("voice_labeler %s ready (db=%s)", VERSION, self.store.db_path)
```

- Line 84: `None` means "use the default config" (see `config.default_config_path`).
- Line 86: opening the store **creates the database and its folder** if they do not exist — a constructor with a side effect, which is worth knowing when testing.
- Line 87: shares the process-wide models; no model is loaded yet.
- Line 90: the path of the last transcript, so a CLI or UI can find the file without guessing the timestamped name.

**Measured:** the constructor itself takes a fraction of a second; the 18–21 s of model loading happens on first use.

### `preload()` (lines 94–96)

```
94  def preload(self) -> dict[str, float]:
96      return self.models.preload()
```

A thin pass-through so callers do not need the `models` attribute.

### `_check_cancel(cancel_event, stage)` (lines 98–102)

```
98  @staticmethod
99  def _check_cancel(cancel_event, stage: str) -> None:
100     if cancel_event is not None and cancel_event.is_set():
101         log.warning("cancelled before stage '%s'", stage)
102         raise CancelledError(f"cancelled before stage '{stage}'")
```

Called before each expensive stage. Because it is only called **between** stages, a cancellation can take up to one stage (here up to ~70 s of diarization) to take effect — documented in MODULE_DOCS section 13.4.

### `_audio_dict(audio, sr)` (lines 104–108)

```
104 @staticmethod
105 def _audio_dict(audio, sr) -> dict[str, Any]:
106     import torch
108     return {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
```

Builds the in-memory file format that both pyannote and faster-whisper accept: a 2-D tensor `(1, samples)` plus the sample rate. `unsqueeze(0)` adds the channel dimension; the waveform is mono, so it is `(1, N)`. This avoids writing a temporary WAV for every embedding call.

### `_crop_to_speech(audio, sr, segments)` (lines 110–114)

```
110 def _crop_to_speech(self, audio, sr, segments) -> np.ndarray:
111     if not segments:
112         return audio
113     pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segments]
114     return np.concatenate(pieces) if pieces else audio
```

Concatenates only the speech regions, so the enrolment voiceprint is not diluted by silence. Line 111 returns the input untouched when the VAD found nothing (which `enroll` rejects anyway). **Subtlety:** the pieces are joined end to end, which slightly changes the prosody at the joins; for an *average* embedding this is harmless.

## `enroll(name, relation, audio_path)` (lines 117–161)

```
117 def enroll(self, name: str, relation: str, audio_path) -> dict:
118     name = (name or "").strip()
119     relation = (relation or "").strip() or ("self" if name.lower() == "ami" else "")
120     if not name:
121         raise ValueError("name is required")
122     path = Path(audio_path)
123     t0 = time.perf_counter()
124     audio, sr = audio_mod.load_audio(path)
125     duration = len(audio) / sr
126     vad_cfg = self.cfg.data["vad"]
127     speech = audio_mod.detect_speech(audio, sr, vad_cfg)
128     speech_s = audio_mod.total_speech_s(speech)
129     log.info("enroll: %.1fs audio, %.1fs speech detected", duration, speech_s)
```

- Line 118: trimming protects the slug and the display label from stray spaces.
- Line 119: **the hard-coded "ami" shortcut** (issue I-2). An empty relation becomes `self` only for the user's own name.
- Lines 120–121: the only required input is a name.
- Lines 124–128: the same loading and VAD as `process_audio`, so an enrolment clip is measured in the same way. Real log line: `enroll: 18.3s audio, 16.6s speech detected`.

```
130     if speech_s < 2.0:
131         raise ValueError(f"only {speech_s:.1f}s of speech in {path.name}; record a clean 20-30s clip")
133     if speech_s < 10.0:
134         log.warning("enroll: only %.1fs of speech (20-30s recommended)", speech_s)
136     clean = self._crop_to_speech(audio, sr, speech)
137     embedding = self.embedder.embed_whole(self._audio_dict(clean, sr))
```

- Lines 130–132: a hard floor of 2 s, with a message that tells the user what to do. Below that, a voiceprint is noise.
- Lines 133–134: between 2 and 10 s it proceeds but warns — the 20–30 s recommendation is not enforced, because the user may not have a longer clip.
- Lines 136–137: speech-only audio → one voiceprint for the whole clip.

```
140     person = self.store.find_person_by_name(name)
141     if person:
142         person_id = person["person_id"]
143         self.store.rename_person(person_id, name, relation)
144         log.info("enroll: adding voiceprint to existing person %s", person_id)
145     else:
146         person_id = self.store.add_person(name=name, relation=relation, kind="known")
147         log.info("enroll: new person %s", person_id)
148     self.store.add_voiceprint(person_id, embedding, source=str(path), quality=speech_s)
```

- Line 140: enrolment is **idempotent by name**: enrolling "ami" again adds a second voiceprint to the same person instead of creating `p_ami_2`. The name is matched case-insensitively.
- Line 143: also refreshes the relation and forces `kind='known'` — so enrolling over an unknown voice converts it.
- Line 148: `source` records the file path (useful when auditing where a voiceprint came from) and `quality` records the seconds of speech.

```
150     elapsed = time.perf_counter() - t0
152     return {
153         "person_id": person_id, "name": name, "relation": relation,
156         "display_label": display_label(name, relation),
157         "speech_s": round(speech_s, 2),
158         "n_voiceprints": self.store.count_voiceprints(person_id),
159         "embedding_model": self.models.embedding_model_name,
160         "enroll_s": round(elapsed, 2),
161     }
```

The eight fields documented in MODULE_DOCS 3.7. `embedding_model` reports which model actually loaded (primary or fallback). **Measured: 23.48 s** for the 18.3 s clip including the first embedding-model load, **15.9 s** for the second.

**Exceptions:** `FileNotFoundError` from loading, `ValueError` for the two validation cases, whatever pyannote raises while embedding.

## `process_audio(audio_path, captured_at=None, cancel_event=None, output_path=None)` (lines 164–276)

The main entry point. Six stages, each timed, with cancellation checks between them.

```
164 def process_audio(self, audio_path, captured_at=None, cancel_event=None, output_path=None) -> dict:
171     path = Path(audio_path)
172     if not path.exists():
173         raise FileNotFoundError(f"audio file not found: {path}")
174     t_start = time.perf_counter()
175     errors: list[dict] = []
176     timings = {"vad_s": 0.0, "diarization_s": 0.0, "stt_s": 0.0, "matching_s": 0.0}
177     log.info("process: %s", path.name)
```

- Lines 172–173: fail fast, before any model is touched.
- Line 174: one clock for the whole run, used for `realtime_factor`.
- Line 176: all four stage timings pre-filled with 0.0, so a stage that is skipped (for example on silence) still has a key — that is why the contract always has the same shape.

### Stage 1 — load (lines 179–187)

```
180     t0 = time.perf_counter()
181     try:
182         sha = audio_mod.sha256_file(path)
183         audio, sr = audio_mod.load_audio(path)
184         duration = len(audio) / sr
185     except Exception as exc:  # noqa: BLE001
186         raise StageError("load", exc) from exc
187     log.info("stage load: %.2fs (duration %.2fs, sha %s...)", ..., sha[:12])
```

Hash first, then decode. Both failures become `StageError("load")` with the cause attached (`from exc` keeps the traceback). The log line prints only the first 12 hex characters of the hash, enough to recognise a file in a log without filling it with 64 characters. **Measured 1.9–2.2 s.**

### Stage 2 — VAD (lines 189–204)

```
190     t0 = time.perf_counter()
191     try:
192         speech = audio_mod.detect_speech(audio, sr, self.cfg.data["vad"])
193         speech_s = audio_mod.total_speech_s(speech)
194     except Exception as exc:
195         raise StageError("vad", exc) from exc
196     timings["vad_s"] = round(time.perf_counter() - t0, 3)
199     if speech_s < 0.3:
201         log.info("process: no speech found, skipping diarization/stt")
202         result = self._empty_result(path, captured_at, duration, sha, timings, t_start)
203         self._save(result, path, output_path)
204         return result
```

- Line 192: the whole `vad` group is passed as a dict, because `audio.detect_speech` expects the raw settings.
- Lines 199–204: **the silence shortcut.** 0.3 s is the threshold below which nothing worth transcribing exists. No model is loaded, the JSON is still written (with empty lists), and the run ends. Measured: RTF 0.01 on the 4 s silence clip.
- Note that `timings["diarization_s"]` stays 0.0 here, which `test_integration.py:41` asserts explicitly.

### Stage 3 — diarization (lines 205–219)

```
205     self._check_cancel(cancel_event, "diarization")
208     t0 = time.perf_counter()
209     try:
210         regular, exclusive = self._diarize(audio, sr)
211     except Exception as exc:
212         raise StageError("diarization", exc) from exc
213     timings["diarization_s"] = round(time.perf_counter() - t0, 3)
214     speakers_found = sorted({t[2] for t in regular})
215     log.info("stage diarization: %.2fs (%d turns, %d speakers: %s)", ...)
219     self._check_cancel(cancel_event, "stt")
```

Two lists come back: `regular` (may contain simultaneous speakers) and `exclusive` (one speaker per instant). Line 214 derives the speaker count from `regular` by collecting distinct labels into a set — this is the number reported in the log and in the failure guide. **Measured 62–72 s.**

### Stage 4 — STT (lines 221–232)

```
221     t0 = time.perf_counter()
223     stt: dict = {"words": [], "text": "", "language": None}
224     try:
225         stt = transcribe(self.models.whisper(), audio, self.cfg)
226     except Exception as exc:
228         log.error("stage stt failed: %r", exc)
229         errors.append({"stage": "stt", "error": repr(exc)})
230     timings["stt_s"] = round(time.perf_counter() - t0, 3)
232     self._check_cancel(cancel_event, "matching")
```

- Line 223: a safe default, so the code below works even after a failure.
- Lines 226–229: **the deliberate non-fatal path.** `repr(exc)` is stored rather than a message, because the type name is the most useful part. The comment in the code says why: a transcription failure must not lose the speaker information.
- **Measured 17.9–19.7 s.**

### Stage 5 — embeddings and matching (lines 234–242)

```
235     t0 = time.perf_counter()
236     try:
237         speakers = self._match_speakers(regular, speech, audio, sr)
238     except Exception as exc:
239         raise StageError("matching", exc) from exc
240     timings["matching_s"] = round(time.perf_counter() - t0, 3)
242     self._check_cancel(cancel_event, "utterances")
```

Unlike STT, a matching failure **is** fatal: without speaker labels the transcript would be misleading, so the caller gets an exception rather than a half-truth. **Measured 2.1–4.5 s.**

### Stage 6 — sentences (lines 244–251)

```
245     status_by_key = {s["speaker_key"]: s for s in speakers}
246     try:
247         utterances = build_utterances(stt["words"], exclusive, regular, status_by_key, self.cfg)
248     except Exception as exc:
249         log.error("stage utterances failed: %r", exc)
250         errors.append({"stage": "utterances", "error": repr(exc)})
251         utterances = []
```

Line 245 turns the speaker list into a lookup by `speaker_key`, which is exactly what `build_utterances` needs to attach `person_id` and `display_label`. Non-fatal, like STT.

### Assemble and save (lines 253–276)

```
253     elapsed = time.perf_counter() - t_start
254     result = {
255         "module": MODULE, "version": VERSION,
257         "source": {"audio_path": str(path.resolve()), "captured_at": captured_at,
260                    "duration_s": round(duration, 3), "sha256": sha},
263         "speakers": speakers, "utterances": utterances,
265         "timings": {**timings, "realtime_factor": round(elapsed / duration, 3) if duration > 0 else 0.0},
269         "errors": errors,
270     }
275     self._save(result, path, output_path)
276     return result
```

Line 258 stores the **absolute** path (`.resolve()`), which is the contract other modules rely on. Line 267 guards against a zero-length file. The same dict is both returned and saved, so a caller can use it without reading the file back.

**Return:** the transcript dict (MODULE_DOCS 3.2). **Side effects:** loads models, writes a voiceprint for every unknown voice, writes the JSON. **Exceptions:** `FileNotFoundError`, `StageError`, `CancelledError`.

## `_match_speakers(regular, speech, audio, sr)` (lines 278–314)

```
278 def _match_speakers(self, regular, speech, audio, sr) -> list[dict]:
279     all_segments = [(t[0], t[1]) for t in regular]
280     by_speaker: dict[str, list[tuple[float, float]]] = {}
281     for s, e, label in regular:
282         by_speaker.setdefault(label, []).append((s, e))
284     speakers: list[dict] = []
285     for key in sorted(by_speaker, key=lambda k: min(s for s, _ in by_speaker[k])):
```

- Lines 280–282: groups the turns by speaker label — the "combine ALL segments of one speaker" rule.
- Line 285: sorts speakers by **when they first spoke**, not alphabetically, so `SPEAKER_01` may appear before `SPEAKER_00` if that person spoke first. This makes the output read in conversation order.

```
286         segments = by_speaker[key]
288         speech_s = audio_mod.total_speech_s(
289             [{"start": s, "end": e} for s, e in segments if self._vad_agrees(s, e, speech)]
290         )
291         embedding, used_s = self.embedder.embed_speaker(self._audio_dict(audio, sr), segments, all_segments)
294         match = self.matcher.match(embedding, speech_s if speech_s > 0 else used_s)
```

- Lines 288–290: counts only the speech the VAD also considers speech — this is what `total_speech_s` in the output reports, and it is the number compared with `matching.min_speech_s`.
- Line 291: the voiceprint, built only from non-overlapping segments, plus how many seconds it actually used.
- Line 294: **the fallback logic** — if the VAD-based count is zero (the diarizer found speech the VAD did not), use the seconds that actually went into the voiceprint. Without this, such a speaker would always be "uncertain".

```
295         if match["status"] == "identified" and match["person_id"]:
296             self.matcher.maybe_adapt(match["person_id"], match["match_score"], embedding)
297         speakers.append({
299             "speaker_key": key, "person_id": match["person_id"], "name": match["name"],
303             "relation": match["relation"], "display_label": match["display_label"],
305             "status": match["status"], "match_score": round(float(match["match_score"]), 4),
306             "best_guess": match["best_guess"],
307             "total_speech_s": round(float(speech_s if speech_s > 0 else used_s), 3),
309         })
```

- Lines 295–296: the adaptive update is only attempted for a confident, named match — and `maybe_adapt` itself checks the switch and the 0.90 score.
- Lines 297–309: the nine speaker fields of the contract. `total_speech_s` uses the same value the matcher was given, so the reported number and the decision always agree.

**Measured log lines from the real run:** `speaker SPEAKER_00 -> ami [identified] score=0.937 speech=12.8s` and `speaker SPEAKER_01 -> nik (friend of ami) [identified] score=0.875 speech=14.6s`.

## `_diarize(audio, sr)` (lines 317–354)

```
325     pipeline = self.models.pipeline()
326     audio_dict = self._audio_dict(audio, sr)
327     kwargs: dict[str, Any] = {}
328     if self.cfg.get("diarization.min_speakers"):
329         kwargs["min_speakers"] = int(self.cfg.get("diarization.min_speakers"))
330     if self.cfg.get("diarization.max_speakers"):
331         kwargs["max_speakers"] = int(self.cfg.get("diarization.max_speakers"))
333     output = pipeline(audio_dict, **kwargs)
334     regular = turns_from_annotation(output.speaker_diarization)
```

- Lines 328–331: `min_speakers`/`max_speakers` are only passed when set (truthiness test, so `0` would also be ignored — harmless).
- Line 333: the actual diarization call. Its output object has `.speaker_diarization` and, in this pyannote version, `.exclusive_speaker_diarization` (verified with `scripts/probe_api.py`).

```
336     if (self.cfg.get("diarization.split_single_speaker", True)
337         and len({t[2] for t in regular}) == 1
339         and "num_speakers" not in kwargs):
341         estimate = self._estimate_speaker_count(audio_dict, regular)
342         if estimate > 1:
344             retry = dict(kwargs)
345             retry["num_speakers"] = estimate
346             output = pipeline(audio_dict, **retry)
347             regular = turns_from_annotation(output.speaker_diarization)
```

- Lines 336–339: **three conditions**: the switch is on, the pipeline found exactly one speaker, and the caller did not already force a count.
- Lines 341–347: if the voiceprint clustering thinks there are more, re-run the whole pipeline with `num_speakers=k`. This doubles the diarization time (the reason RTF rises to ~3.5 on such clips) but took the two-speaker turns clip from 55 % to 92 % correct. **Issue I-3:** it never fires when the pipeline says 2 and there are 3 — exactly the local-TTS failure.

```
349     exclusive_ann = getattr(output, "exclusive_speaker_diarization", None)
350     if self.cfg.get("diarization.use_exclusive", True) and exclusive_ann is not None:
351         exclusive = turns_from_annotation(exclusive_ann)
352     else:
353         exclusive = regular
354     return regular, exclusive
```

The exclusive output is used for sentence labelling when available; otherwise the regular turns are used for both roles. `getattr(..., None)` means an older pyannote that lacks the attribute simply falls back.

## `_estimate_speaker_count(audio_dict, regular)` (lines 356–400)

```
358     min_turn = float(self.cfg.get("diarization.split_min_turn_s", 0.8))
359     threshold = float(self.cfg.get("diarization.split_similarity_threshold", 0.30))
360     min_speech = float(self.cfg.get("diarization.split_min_cluster_speech_s", 2.0))
361     max_speakers = int(self.cfg.get("diarization.max_speakers_auto", 4))
363     turns = [(s, e) for s, e, _ in regular if e - s >= min_turn]
364     if len(turns) < 3:
365         return 1
```

- Line 363: only turns long enough to give a reliable voiceprint.
- Lines 364–365: with fewer than three turns, clustering is meaningless, so the answer is "one speaker".

```
366     try:
367         vecs = np.stack([self.embedder._embed_segment(audio_dict, s, e) for s, e in turns])
368     except Exception as exc:
369         log.warning("speaker-count estimate failed: %r", exc)
370         return 1
371     vecs = np.stack([normalize(v) for v in vecs])
372     from scipy.cluster.hierarchy import fcluster, linkage
373     from scipy.spatial.distance import pdist
375     distances = pdist(vecs, metric="cosine")
376     if distances.size == 0:
377         return 1
378     labels = fcluster(linkage(distances, method="average"), t=1.0 - threshold, criterion="distance")
```

- Line 367: calls a **private** method of the embedder (issue I-4).
- Lines 368–370: a failure here is not fatal — the module keeps the pipeline's original answer.
- Line 375: pairwise cosine distances.
- Line 378: average-linkage hierarchical clustering, cut at distance `1 − 0.30 = 0.70`, i.e. two turns are the same person if their cosine similarity is at least 0.30.

```
379     clusters: dict[int, list[int]] = {}
380     for idx, label in enumerate(labels):
381         clusters.setdefault(int(label), []).append(idx)
382     valid = {k: idxs for k, idxs in clusters.items()
383              if sum(turns[i][1] - turns[i][0] for i in idxs) >= min_speech}
388     centroids = {k: normalize(vecs[idxs].mean(axis=0)) for k, idxs in valid.items()}
389     keys = list(centroids)
390     for i, a in enumerate(keys):
391         for b in keys[i + 1:]:
392             if float(np.dot(centroids[a], centroids[b])) >= threshold:
393                 log.info("speaker-count estimate: clusters %s/%s too similar; keeping %d", ...)
394                 valid.pop(b, None)
395     count = len(valid)
400     return min(max(count, 1), max_speakers)
```

- Lines 382–384: a cluster needs at least 2 s of speech in total — this is what stops a cough becoming a person.
- Lines 388–394: the guard against **prosody splitting**: if two cluster centroids are still 0.30 similar, they are probably one person with a varied voice, so the smaller is dropped.
- Line 400: clamped to `[1, max_speakers_auto]`, so the pipeline is never asked for 0 or 20 speakers.

**Weakness:** the thresholds are absolute cosine values taken from the older synthetic voices; a different embedding model or very different audio would need new values.

## `_vad_agrees(start, end, speech)` (lines 402–407)

```
402 @staticmethod
403 def _vad_agrees(start: float, end: float, speech: list[dict]) -> bool:
404     for seg in speech:
405         if min(end, seg["end"]) - max(start, seg["start"]) > 0.1:
406             return True
407     return False
```

True if at least **0.1 s** (hard-coded) of the diarizer's turn is also marked as speech by the VAD. Used only to compute `total_speech_s` for matching.

## `_empty_result(...)` (lines 409–424)

```
409 def _empty_result(self, path, captured_at, duration, sha, timings, t_start) -> dict:
410     elapsed = time.perf_counter() - t_start
411     return {
412         "module": MODULE, "version": VERSION,
414         "source": {"audio_path": str(path.resolve()), "captured_at": captured_at,
417                    "duration_s": round(duration, 3), "sha256": sha},
420         "speakers": [], "utterances": [],
422         "timings": {**timings, "realtime_factor": round(elapsed / duration, 3) if duration else 0.0},
423         "errors": [],
424     }
```

The silence result. It deliberately has the **same shape** as a normal transcript, so a caller never has to special-case "no speech". Line 422's `if duration else 0.0` also covers a zero-length file (which the load stage would have produced only if the file decoded to nothing).

## `_save(result, source_path, output_path)` (lines 426–438)

```
426 def _save(self, result, source_path: Path, output_path) -> Path:
427     if output_path is not None:
428         out = Path(output_path)
429     else:
430         out_dir = self.cfg.path("storage.output_dir")
431         stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
432         out = out_dir / f"{source_path.stem}_{stamp}.json"
433     out.parent.mkdir(parents=True, exist_ok=True)
434     with open(out, "w", encoding="utf-8") as fh:
435         json.dump(result, fh, ensure_ascii=False, indent=2)
436     self.last_json_path = out
437     log.info("process: transcript saved to %s", out)
438     return out
```

- Lines 427–432: an explicit path wins; otherwise `<audio name>_<local timestamp>.json` in `storage.output_dir`. **Local time** (line 431) versus UTC everywhere else — documented in MODULE_DOCS 3.5.
- Line 433: creates the output folder, so a fresh install works.
- Line 435: `ensure_ascii=False` keeps accented names readable; `indent=2` makes the file human-diffable.
- Line 436: remembers the path for the CLI's "transcript written to" line.

**Weakness:** two runs on the same file in the same second overwrite each other (the timestamp has one-second resolution).

## `render_transcript(json_path)` (lines 441–472)

```
441 def render_transcript(self, json_path) -> dict:
447     path = Path(json_path)
448     with open(path, "r", encoding="utf-8") as fh:
449         data = json.load(fh)
450     labels: dict[str, dict] = {}
451     for speaker in data.get("speakers", []):
452         pid = speaker.get("person_id")
453         person = self.store.get_person(pid) if pid else None
454         if person:
455             labels[pid] = {
456                 "name": person["name"], "relation": person["relation"],
458                 "display_label": display_label(person["name"], person["relation"]) if person["kind"] == "known" else (person["name"] or "unknown"),
461                 "status": "identified" if person["kind"] == "known" else "unknown",
462             }
463         elif pid:
464             labels[pid] = {"name": "", "relation": "", "display_label": "deleted person", "status": "unknown"}
```

- Lines 451–462: for every speaker with a `person_id`, re-read the person from the **current** database and rebuild the label. This is the "labels are resolved at read time" design: rename once, every old transcript shows the new name.
- Line 463–464: a `person_id` that no longer exists (deleted person) renders as `"deleted person"` — the only signal that data was removed.
- **Issue I-5:** `status` is set from the person's `kind`, so a speaker that was `uncertain` in the original run is presented as `identified` after a rename. The number `match_score` is left as measured, so the two can contradict each other.

```
465     if pid and pid in labels:
466         speaker.update(labels[pid])
467         speaker["status"] = labels[pid]["status"]
468     for utt in data.get("utterances", []):
469         pid = utt.get("person_id")
470         if pid in labels:
471             utt["display_label"] = labels[pid]["display_label"]
472     return data
```

- Line 466: replaces `name`, `relation`, `display_label` and `status` on the speaker entry (line 467 is redundant, since `update` already set it — harmless).
- Lines 468–471: sentences get the new display label; their `person_id` is unchanged. Note that `best_guess` on uncertain speakers is **not** re-resolved.

**Side effects:** reads a file and the database; writes nothing (the caller decides whether to save). **Exceptions:** `FileNotFoundError`, `json.JSONDecodeError`.

## `rename_person(person_id, name, relation)` (lines 475–487)

```
475 def rename_person(self, person_id, name, relation) -> dict:
476     person = self.store.get_person(person_id)
477     if not person:
478         raise KeyError(f"unknown person_id: {person_id}")
479     self.store.rename_person(person_id, name, relation)
480     log.info("renamed %s -> %s (%s)", person_id, name, relation)
481     return {"person_id": person_id, "name": name, "relation": relation,
485             "display_label": display_label(name, relation), "was": person["name"] or person["kind"]}
```

- Lines 476–478: an explicit `KeyError` instead of a silent no-op, so a typo in the CLI is obvious.
- Line 479: the database call that also flips `kind` to `known`.
- Line 486: `"was"` reports the old name, or the old `kind` if the name was empty (`unknown_voice_1`'s name is not empty, so in practice this is the old name).

**Real output** (captured on a throwaway database): `{"person_id": "p_unknown_voice_1", "name": "sarah", "relation": "daughter of ami", "display_label": "sarah (daughter of ami)", "was": "unknown_voice_1"}`.

## `delete_person(person_id)` (lines 489–495)

```
489 def delete_person(self, person_id) -> dict:
490     person = self.store.get_person(person_id)
491     if not person:
492         raise KeyError(f"unknown person_id: {person_id}")
493     self.store.delete_person(person_id)
494     log.info("deleted person %s and all their voiceprints", person_id)
495     return {"person_id": person_id, "deleted": True, "name": person["name"]}
```

Same guard, then the database delete with its `VACUUM`. The person's name is returned so the caller can confirm what was deleted. **What it does not delete:** transcripts, log lines, the enrolment audio file (MODULE_DOCS 7.5). **Real output:** `{"person_id": "p_unknown_voice_1", "deleted": true, "name": "sarah"}`.

## `list_people()` (lines 497–503)

```
497 def list_people(self) -> list[dict]:
498     people = self.store.list_persons()
499     for p in people:
500         p["display_label"] = display_label(p["name"], p["relation"]) if p["kind"] == "known" else p["name"]
503     return people
```

Adds the display label to each row. Unknown voices show their raw name (`unknown_voice_1`) rather than going through `display_label`, which would give `"unknown_voice_1 ()"`.

## `calibrate()` (lines 506–555)

```
506 def calibrate(self) -> dict:
508     prints = self.store.voiceprints()
509     known = [p for p in prints if (self.store.get_person(p["person_id"]) or {}).get("kind") == "known"]
```

- Line 508: every voiceprint in the database.
- Line 509: keeps only prints of **known** people — unknown voices have no second clip to compare with, and including them would inflate the "different speaker" numbers with strangers compared to each other.

```
512     by_person: dict[str, list[np.ndarray]] = {}
513     for p in known:
514         by_person.setdefault(p["person_id"], []).append(normalize(p["embedding"]))
515     pids = list(by_person)
516     for i, pid in enumerate(pids):
517         vecs = by_person[pid]
518         for a in range(len(vecs)):
519             for b in range(a + 1, len(vecs)):
520                 same.append(float(np.dot(vecs[a], vecs[b])))
521         for other in pids[i + 1:]:
522             for va in vecs:
523                 for vb in by_person[other]:
524                     different.append(float(np.dot(va, vb)))
```

- Lines 518–520: every **pair of prints of the same person** → same-speaker similarities. With one print per person this list is empty, which is exactly what the real run showed (`same_speaker: {"n": 0}` plus the note at line 553).
- Lines 521–524: every print of person A against every print of person B, each pair counted once (`pids[i+1:]`).

```
526     def stats(values) -> dict:
527         if not values:
528             return {"n": 0}
529         arr = np.asarray(values)
530         return {"n": len(values), "min": ..., "median": ..., "max": ...}
```

A tiny helper returning counts and the three most useful numbers; an empty list gives just `{"n": 0}` so the output shape stays stable.

```
538     suggestion = None
539     if same and different:
540         suggestion = round((same_stats["min"] + diff_stats["max"]) / 2, 3)
541     report = {
542         "people": len(pids), "voiceprints": len(known),
544         "same_speaker": same_stats, "different_speaker": diff_stats,
546         "current_thresholds": {"identified": ..., "uncertain": ...},
550         "suggested_identified_threshold": suggestion,
551     }
552     if same_stats.get("n") == 0:
553         report["note"] = "enroll at least two clips of the same person to measure same-speaker similarity"
554     return report
```

- Lines 538–540: the midpoint between the **worst same-speaker** score and the **best different-speaker** score — the natural place for a threshold. `None` when either list is empty, because then there is nothing to separate.
- Lines 552–553: the note I actually saw in the real run, which is the honest answer to "why is there no suggestion?".

**Reads:** the whole `voiceprints` table plus one person lookup per print. **Writes:** nothing. **Cost:** negligible at this scale; quadratic in the number of prints.

---

<!-- walkthrough file: code_walkthrough\12_cli.md -->

# `voice_labeler/cli.py` (162 lines)

**Purpose:** the command-line front end: argument parsing, the eight subcommands (`enroll`, `process`, `rename`, `delete`, `list-people`, `calibrate`, `render`, `preload`), background launching and cooperative cancellation.

**Imports and why:**
- `argparse` — parsing.
- `json` — pretty-printing results.
- `subprocess`, `sys` — launching the detached background process.
- `threading`, `time` — the cancel-file watcher thread.
- `Path` — paths.
- `.pipeline.CancelledError, VoiceLabeler` — the API.

**Who calls it:** `voice_labeler/__main__.py:3`, `tests/smoke_cli.py:24` (through `python -m`).

## Helpers (lines 25–42)

```
25  def _print(obj) -> None:
26      print(json.dumps(obj, ensure_ascii=False, indent=2))
```

Every command prints JSON, so the output is machine-readable and identical to what the API returns. `ensure_ascii=False` keeps names with accents readable in the terminal.

```
31  def _watch_cancel_file(path: Path, event: threading.Event) -> threading.Thread:
32      def loop() -> None:
33          while not event.is_set():
34              if path.exists():
35                  event.set()
36                  return
37              time.sleep(0.2)
39      thread = threading.Thread(target=loop, daemon=True)
40      thread.start()
41      return thread
```

Polls for the cancel file every 0.2 s and sets the event when it appears. `daemon=True` means the thread never keeps the process alive after the main work is done. It is **never stopped explicitly** — when the event is set it returns, and if the work finishes first the process exits and the daemon thread dies with it.

## `cmd_enroll` (lines 44–47)

```
44  def cmd_enroll(args) -> int:
45      lab = VoiceLabeler(args.config)
46      _print(lab.enroll(args.name, args.relation, args.audio))
47      return 0
```

Three lines: build the labeler (which loads the config and opens the database), call the API, print. Every simple command follows this pattern, which is why the CLI has no logic of its own to get wrong.

## `cmd_process` (lines 50–91)

### Background branch (lines 51–75)

```
51      if args.background:
52          cmd = [sys.executable, "-m", "voice_labeler", "process", str(Path(args.audio).resolve())]
53          if args.captured_at: cmd += ["--captured-at", args.captured_at]
55          if args.out: cmd += ["--out", str(Path(args.out).resolve())]
57          if args.cancel_file: cmd += ["--cancel-file", str(Path(args.cancel_file).resolve())]
59          if args.config: cmd += ["--config", str(Path(args.config).resolve())]
61          log_path = Path(args.background_log or (Path(args.audio).with_suffix(".background.log")))
62          creationflags = 0
63          if sys.platform == "win32":
64              creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
65          with open(log_path, "ab") as log_fh:
66              proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, creationflags=creationflags)
67          _print({"status": "started in background", "pid": proc.pid, "log": str(log_path), "cancel_with": ...})
75          return 0
```

- Line 52: re-launches **itself** with `sys.executable`, which guarantees the background job uses the same virtual environment and the same module.
- Lines 53–59: every path is resolved to an absolute one, because the child inherits the current directory only by luck — if the parent's terminal closes, relative paths could break.
- Line 61: the log file defaults to `<audio>.background.log`, which is where the failure guide tells the operator to look.
- Lines 62–64: on Windows, `DETACHED_PROCESS` + `CREATE_NEW_PROCESS_GROUP` make the child survive the parent's exit and ignore Ctrl-C sent to the parent's group.
- Line 66: both stdout and stderr go to the log file (the module logs to stderr through the console handler). `"ab"` appends, so repeated runs accumulate.
- Line 67: the parent returns immediately with the pid — the caller can poll for the JSON file.

**Not handled:** the child failing to start (a `Popen` error would propagate), and the log file being locked by another process.

### Foreground branch (lines 77–91)

```
77      lab = VoiceLabeler(args.config)
78      cancel = threading.Event()
79      if args.cancel_file:
80          _watch_cancel_file(Path(args.cancel_file), cancel)
81      try:
82          result = lab.process_audio(args.audio, args.captured_at, cancel_event=cancel, output_path=args.out)
85      except CancelledError as exc:
86          print(f"cancelled: {exc}", file=sys.stderr)
87          return 130
88      _print(result)
89      if lab.last_json_path:
90          print(f"\ntranscript written to: {lab.last_json_path}", file=sys.stderr)
91      return 0
```

- Lines 79–80: the watcher runs only when a cancel file was named.
- Line 82: **the fix for a real bug** — the original version dropped `args.out`, so `--out` was silently ignored (found by `smoke_cli.py`, section 17.2 of MODULE_DOCS).
- Lines 85–87: a cancellation is not an error: exit code 130 (the Unix convention for SIGINT) and a one-line message. `smoke_cli.py:85-90` checks both the code and that no JSON was written.
- Line 89–90: the file path goes to **stderr**, so stdout stays pure JSON for a caller that parses it.

## `cmd_rename` / `cmd_delete` (lines 94–108)

```
94  def cmd_rename(args) -> int:
95      lab = VoiceLabeler(args.config)
96      _print(lab.rename_person(args.person_id, args.name, args.relation))
97      return 0
99  def cmd_delete(args) -> int:
100     lab = VoiceLabeler(args.config)
101     if not args.yes:
102         answer = input(f"Delete {args.person_id} and all their voiceprints? [y/N] ").strip().lower()
103         if answer not in ("y", "yes"):
104             print("aborted")
105             return 1
106     _print(lab.delete_person(args.person_id))
107     return 0
```

`delete` is the only interactive command: without `--yes` it asks, and anything other than `y`/`yes` aborts with exit code 1. That protects against a typo destroying a voiceprint. **Edge case:** `input()` raises `EOFError` if stdin is closed (for example when run from a scheduler) — that would propagate to the generic handler and print `error: ...`.

## `cmd_list` (lines 111–120)

```
111 def cmd_list(args) -> int:
112     lab = VoiceLabeler(args.config)
113     people = lab.list_people()
114     if not people:
115         print("no people enrolled yet")
116         return 0
117     width = max(len(p["person_id"]) for p in people)
118     for p in people:
119         print(f"{p['person_id']:<{width}}  {p['kind']:<8} {p['display_label']:<32} prints={p['n_voiceprints']}")
```

The only command that prints a **table** instead of JSON, because it is for humans. Line 117 computes the column width from the longest id so the columns line up. **Real output:**

```
p_unknown_voice_1    known    sarah (daughter of ami)          prints=1
p_unknown_voice_1_2  unknown  unknown_voice_1                  prints=1
```

## `cmd_calibrate`, `cmd_render`, `cmd_preload` (lines 123–139)

```
123 def cmd_calibrate(args) -> int:
124     lab = VoiceLabeler(args.config)
125     _print(lab.calibrate())
126     return 0
129 def cmd_render(args) -> int:
130     lab = VoiceLabeler(args.config)
131     data = lab.render_transcript(args.json_path)
132     _print(data)
133     return 0
136 def cmd_preload(args) -> int:
137     lab = VoiceLabeler(args.config)
138     _print({"load_times_s": lab.preload()})
139     return 0
```

- `render` takes the **transcript** path (line 131) — this is the second bug that was found and fixed: an earlier version passed the transcript path to `VoiceLabeler()` as if it were a config file.
- `preload` wraps the timings in `{"load_times_s": ...}` so the output is a JSON object rather than a bare number map.

## `build_parser()` (lines 142–185)

```
142 def build_parser() -> argparse.ArgumentParser:
143     parser = argparse.ArgumentParser(prog="voice_labeler", description="Offline speaker-labelled transcription")
144     parser.add_argument("--config", help="path to config.yaml")
145     sub = parser.add_subparsers(dest="command", required=True)
```

- Line 144: `--config` is a **global** option, so it must come **before** the subcommand (`python -m voice_labeler --config x.yaml process ...`). That is a common trip-up.
- Line 145: `required=True` means a bare `python -m voice_labeler` prints usage and exits with code 2.

Each subparser is a few `add_argument` calls; the interesting ones:

- `enroll`: `--name` and `--audio` are required, `--relation` defaults to `""` (which then triggers the "self" shortcut for "ami" inside the pipeline).
- `process`: the audio path is positional; `--background`, `--background-log`, `--cancel-file`, `--out`, `--captured-at` are optional.
- `rename`: positional `person_id`, required `--name` and `--relation` — the relation is **required** here, unlike in `enroll`.
- `delete`: `--yes` skips the prompt.
- `render`: a positional `json_path`.

`set_defaults(func=...)` on each subparser is what lets `main` dispatch with one line.

## `main(argv=None)` (lines 188–201)

```
188 def main(argv: list[str] | None = None) -> int:
189     args = build_parser().parse_args(argv)
190     try:
191         return args.func(args)
192     except KeyboardInterrupt:
193         print("interrupted", file=sys.stderr)
194         return 130
195     except Exception as exc:  # noqa: BLE001
196         print(f"error: {exc}", file=sys.stderr)
197         return 1
```

- Line 189: `argv=None` means "use `sys.argv`", which is what `__main__.py` relies on.
- Line 191: the dispatch.
- Lines 192–194: Ctrl-C is reported like a cancellation.
- Lines 195–197: **the catch-all**. Every exception becomes `error: <message>` on stderr and exit code 1. That is friendly for a user but hides tracebacks — for debugging, run the API directly or look at the log file, which keeps the full stack only if the logging level is DEBUG (it is not by default). This is a deliberate trade-off worth telling the integrator about.

**Summary:** no network, no ports; writes transcripts (through the pipeline), the database, the log file and `<audio>.background.log`. **Global state:** none beyond the process-wide `ModelManager`.

---

<!-- walkthrough file: code_walkthrough\13_test_unit.md -->

# `tests/test_unit.py` (153 lines)

**Purpose:** 14 fast tests of the pure logic — config, database, matching rules, sentence building, read-time relabelling. **No model is loaded**, so the whole file runs in about a second, which is what makes it usable after every change.

**Imports and why:** `json` (building a fake transcript), `sys`/`Path` (putting the project root on `sys.path` so `import voice_labeler` works when pytest runs from anywhere), `numpy` (test vectors), `pytest` (fixtures and `pytest.raises`), and the four modules under test.

```
11  ROOT = Path(__file__).resolve().parent.parent
12  sys.path.insert(0, str(ROOT))
```

Line 12 is a common pattern for a project that is not installed as a package: it makes `voice_labeler` importable from the repository root. The `# noqa: E402` comments on the imports below it silence the linter's "import not at top of file".

## Fixtures (lines 20–37)

```
20  @pytest.fixture()
21  def cfg() -> Config:
22      c = Config.load(ROOT / "config.yaml")
23      return c
26  @pytest.fixture()
27  def store(tmp_path) -> VoiceStore:
28      return VoiceStore(tmp_path / "test.db")
```

- Lines 21–23: a **fresh** `Config` per test, loaded from the real `config.yaml`, so a test can `cfg.set(...)` without affecting the next one.
- Lines 27–28: a database in pytest's temporary folder, deleted by pytest afterwards — no test can pollute `voice_labeler.db`.

```
31  def vec(angle_deg: float, dim: int = 16) -> np.ndarray:
32      """A unit vector at `angle_deg` from the first axis."""
33      a = np.deg2rad(angle_deg)
34      v = np.zeros(dim, dtype=np.float32)
35      v[0] = np.cos(a)
36      v[1] = np.sin(a)
37      return normalize(v)
```

The key testing trick of this file: a unit vector at a chosen angle gives an **exact, known cosine similarity**. Two vectors at angles `a` and `b` have `cos(a − b)` similarity, so `vec(0)` vs `vec(50)` is exactly 0.643 — which is how the tests land precisely inside the uncertain band. 16 dimensions instead of 256 keeps the tests fast and readable.

## Config tests (lines 41–51)

```
41  def test_config_defaults_and_dotted_access(cfg):
42      assert cfg.get("stt.model") == "small"
43      assert cfg.get("matching.identified_threshold") > cfg.get("matching.uncertain_threshold")
44      assert cfg.get("does.not.exist", 42) == 42
```

Line 43 is an invariant worth testing: if someone edits the YAML and swaps the thresholds, matching would behave absurdly and this test fails. Line 44 checks the `default` parameter.

```
47  def test_config_path_resolves_relative(tmp_path):
48      cfg_file = tmp_path / "c.yaml"
49      cfg_file.write_text("storage:\n  db_path: data/x.db\n", encoding="utf-8")
50      c = Config.load(cfg_file)
51      assert c.path("storage.db_path") == (tmp_path / "data" / "x.db").resolve()
```

Writes a minimal config into a temp folder and checks that a relative database path resolves **against that folder**. This is the behaviour that lets several configs live in different folders without clashing.

## Database tests (lines 55–79)

```
55  def test_person_ids_are_readable_and_unique(store):
56      a = store.add_person("ami", "self")
57      b = store.add_person("Nik", "friend of ami")
58      c = store.add_person("ami", "self")          # same name again -> suffixed id
59      assert a == "p_ami"
60      assert b == "p_nik"
61      assert c == "p_ami_2"
62      assert store.find_person_by_name("nik")["person_id"] == "p_nik"
```

Checks the readable-id promise (`p_ami`), lower-casing (`Nik` → `p_nik`), the collision suffix, and case-insensitive name lookup. Note that the third call uses `add_person` directly, which does **not** reuse the existing person — that is `enroll`'s job (`find_person_by_name` first), tested indirectly in the integration tests.

```
65  def test_voiceprints_and_centroid(store):
66      pid = store.add_person("ami", "self")
67      store.add_voiceprint(pid, vec(0))
68      store.add_voiceprint(pid, vec(10))
69      centroid = store.centroids()[pid]
70      assert abs(float(np.linalg.norm(centroid)) - 1.0) < 1e-5
71      assert float(np.dot(centroid, vec(5))) > 0.99
```

The centroid of 0° and 10° must be a unit vector pointing at about 5°, so its similarity to `vec(5)` is above 0.99. This pins down both the normalisation and the averaging.

```
74  def test_delete_person_removes_voiceprints(store):
77      assert store.delete_person(pid) is True
78      assert store.get_person(pid) is None
79      assert store.voiceprints(pid) == []
```

Deletion removes the person **and** the prints, and returns `True`. This is the privacy promise of MODULE_DOCS 7.5 in one test.

## Matcher tests (lines 83–143)

```
83  def test_display_label_rules():
84      assert display_label("ami", "self") == "ami"
85      assert display_label("nik", "friend of ami") == "nik (friend of ami)"
86      assert display_label("", "") == "unknown"
```

The exact label format the prompt asked for.

```
89  def test_identified_when_above_threshold(cfg, store):
93      res = m.match(vec(5), speech_s=10.0)      # cos ~0.996
94      assert res["status"] == "identified"
95      assert res["person_id"] == pid
```

With the real calibrated threshold (0.42) a 0.996 match is named, with the id.

```
99  def test_uncertain_band_keeps_name_empty(cfg, store):
100     cfg.set("matching.identified_threshold", 0.7)
101     cfg.set("matching.uncertain_threshold", 0.4)
105     res = m.match(vec(50), speech_s=10.0)     # cos 0.64 -> middle band
106     assert res["status"] == "uncertain"
107     assert res["name"] == ""
108     assert res["best_guess"] == "ami"
109     assert res["person_id"] is None
```

The central safety property, tested with thresholds forced so the angle lands mid-band: **status uncertain, name empty, only a guess, and no id.** A regression here would mean the module started naming people it is unsure about.

```
112 def test_short_speech_is_always_uncertain(cfg, store):
117     res = m.match(vec(0), speech_s=1.2)       # perfect match but too short
118     assert res["status"] == "uncertain"
119     assert res["name"] == ""
```

A **perfect** match with 1.2 s of speech must still be uncertain — the short-speech rule outranks the score.

```
122 def test_unknown_voice_is_persistent(cfg, store):
126     first = m.match(vec(90), speech_s=8.0)    # cos 0 with ami -> unknown
127     assert first["status"] == "unknown"
128     assert first["display_label"] == "unknown_voice_1"
129     again = m.match(vec(88), speech_s=8.0)    # same stranger later
130     assert again["person_id"] == first["person_id"]
131     other = m.match(vec(180), speech_s=8.0)   # a different stranger
132     assert other["display_label"] == "unknown_voice_2"
```

Three cases in one test: a new stranger gets `unknown_voice_1`; a *similar* stranger (88°, cos 0.999 against the stored 90°) reuses that id; a very different one (180°, cos −1) gets `unknown_voice_2`. This is the "same stranger keeps the same id" behaviour.

```
135 def test_adaptive_update_only_when_enabled_and_confident(cfg, store):
139     assert m.maybe_adapt(pid, 0.99, vec(0)) is False          # disabled by default
140     cfg.set("adaptive_voiceprint.enabled", True)
141     assert m.maybe_adapt(pid, 0.50, vec(0)) is False          # not confident
142     assert m.maybe_adapt(pid, 0.99, vec(0)) is True
143     assert store.count_voiceprints(pid) == 2
```

All three guards of `maybe_adapt` plus the count of stored prints.

## Utterance tests (lines 147–172)

```
147 def test_speaker_at_handles_gaps():
148     turns = [(0.0, 1.0, "A"), (1.5, 2.5, "B")]
149     assert speaker_at(turns, 0.5) == "A"
150     assert speaker_at(turns, 2.0) == "B"
151     assert speaker_at(turns, 1.2) is None
```

Inside a turn, inside another turn, and in the **gap** — the `None` case is what makes `nearest_speaker` necessary.

```
154 def test_build_utterances_groups_and_flags_overlap(cfg):
155     words = [
156         {"start": 0.0, "end": 0.4, "word": " Hello"},
157         {"start": 0.4, "end": 0.9, "word": " there."},
158         {"start": 3.0, "end": 3.4, "word": " Yes."},
159     ]
160     exclusive = [(0.0, 1.0, "SPEAKER_00"), (2.8, 3.6, "SPEAKER_01")]
161     regular = exclusive + [(0.5, 0.8, "SPEAKER_01")]   # short simultaneous speech
166     utts = build_utterances(words, exclusive, regular, status, cfg)
167     assert len(utts) == 2
168     assert utts[0]["text"] == "Hello there."
169     assert utts[0]["speaker_key"] == "SPEAKER_00"
170     assert utts[0]["overlap"] is True          # SPEAKER_01 overlaps 0.5-0.8
171     assert utts[1]["display_label"] == "nik (friend of ami)"
172     assert [u["id"] for u in utts] == [1, 2]
```

A miniature conversation: two words by `SPEAKER_00`, a 2-second gap, one word by `SPEAKER_01`, while `SPEAKER_01` also "talks over" 0.5–0.8 s of the first sentence in the regular turns. The test checks the grouping, the word joining (`" Hello"` + `" there."` → `"Hello there."`), the overlap flag from the *regular* turns, the display label lookup, and that ids are 1-based and ordered.

## Read-time relabelling (lines 176–193)

```
176 def test_render_transcript_uses_new_name(tmp_path, cfg, store):
179     pid = store.add_person("unknown_voice_1", "", kind="unknown")
180     transcript = {
181         "speakers": [{"speaker_key": "SPEAKER_00", "person_id": pid, "display_label": "unknown_voice_1"}],
182         "utterances": [{"id": 1, "person_id": pid, "display_label": "unknown_voice_1", "text": "hi"}],
183     }
184     path = tmp_path / "t.json"
185     path.write_text(json.dumps(transcript), encoding="utf-8")
187     lab = object.__new__(VoiceLabeler)          # skip model loading
188     lab.store = store
189     lab.rename_person(pid, "nik", "friend of ami")
190     out = lab.render_transcript(path)
191     assert out["speakers"][0]["display_label"] == "nik (friend of ami)"
192     assert out["speakers"][0]["status"] == "identified"
193     assert out["utterances"][0]["display_label"] == "nik (friend of ami)"
```

- Line 187: `object.__new__(VoiceLabeler)` creates an instance **without calling `__init__`**, so no config is loaded, no database file is opened and no models are touched. Only `store` is set, because that is all `render_transcript` and `rename_person` use. This is the trick that keeps the test fast; it is slightly fragile, because it silently breaks if those methods start using `self.cfg`.
- Lines 189–193: the full "rename an unknown voice, then an old transcript shows the new name" story — the promise made in MODULE_DOCS section 10.

**What this file does not test:** anything that needs a model (that is `test_integration.py`), the CLI, the background/cancel logic (that is `smoke_cli.py`), and error paths such as a deleted person being rendered.

**Result:** 14 passed in about 1 s (measured as part of the 19-passed run).

---

<!-- walkthrough file: code_walkthrough\14_test_integration.md -->

# `tests/test_integration.py` (65 lines)

**Purpose:** five tests that run the **real models** on the **real test clips** through the public API. They check behaviour, not accuracy numbers (accuracy is `run_eval.py`'s job).

**Imports and why:** `os` (the `RUN_SLOW` switch), `sys`/`Path` (import path), `pytest`, and the pipeline.

```
16  AUDIO = ROOT / "tests" / "audio"
17  pytestmark = pytest.mark.skipif(
18      os.environ.get("RUN_SLOW") != "1", reason="set RUN_SLOW=1 to run model-based tests"
19  )
```

The module-level mark skips **every** test in the file unless `RUN_SLOW=1`. This matters because a normal `pytest` run must stay fast, and because the models need the licence and the token to be present — a CI machine without them would fail for the wrong reason.

## The fixture (lines 22–34)

```
22  @pytest.fixture(scope="module")
23  def lab(tmp_path_factory) -> VoiceLabeler:
24      tmp = tmp_path_factory.mktemp("it")
25      cfg = Config.load()
26      cfg.set("storage.db_path", str(tmp / "it.db"))
27      cfg.set("storage.output_dir", str(tmp / "out"))
28      cfg.set("logging.file", str(tmp / "it.log"))
29      cfg_path = tmp / "config.yaml"
30      cfg.save(cfg_path)
31      labeler = VoiceLabeler(cfg_path)
32      labeler.enroll("ami", "self", AUDIO / "enroll_ami.wav")
33      labeler.enroll("nik", "friend of ami", AUDIO / "enroll_nik.wav")
34      return labeler
```

- Line 23: `scope="module"` means the fixture runs **once** for all five tests, so the models load once (~25 s) instead of five times. This is why the whole file takes about 2.5 minutes.
- Lines 25–28: starts from the real config but redirects the database, the output folder and the log into a pytest temp folder, so the tests can never touch the user's data.
- Line 30: **absolute paths** are written into the temp config. This is the workaround for the `Config.path` behaviour described in issue I-12: a relative path would have been resolved against the temp folder and would have landed somewhere unexpected.
- Lines 32–33: enrols both voices through the public API, which also exercises `enroll`.

## The five tests

```
37  def test_silence_is_almost_free(lab):
38      result = lab.process_audio(AUDIO / "silence_test.wav")
39      assert result["speakers"] == []
40      assert result["utterances"] == []
41      assert result["timings"]["diarization_s"] == 0.0      # models were never run
42      assert result["timings"]["realtime_factor"] < 0.2
```

The silence shortcut. Line 41 is the interesting assertion: it proves no model ran, which is a **performance guarantee**, not just a result check. A regression that started diarizing silence would fail here rather than quietly costing a minute per silent file.

```
45  def test_two_enrolled_speakers_are_identified(lab):
46      result = lab.process_audio(AUDIO / "turns_test.wav")
47      labels = {s["display_label"]: s["status"] for s in result["speakers"]}
48      assert labels.get("ami") == "identified"
49      assert labels.get("nik (friend of ami)") == "identified"
50      assert result["utterances"]
51      assert all(u["person_id"] for u in result["utterances"])
52      assert result["source"]["sha256"]
```

The happy path on the two-speaker clip: both people named, sentences produced, every sentence has a `person_id`, and the hash is present. Note it does **not** assert a particular number of sentences or a particular accuracy — that would make the test brittle; the exact numbers belong in `run_eval.py`.

```
55  def test_stranger_becomes_unknown_voice(lab):
56      result = lab.process_audio(AUDIO / "stranger_test.wav")
57      statuses = {s["display_label"]: s["status"] for s in result["speakers"]}
58      unknown = [k for k, v in statuses.items() if v == "unknown"]
59      assert unknown, f"expected an unknown voice, got {statuses}"
60      assert unknown[0].startswith("unknown_voice_")
```

The unknown-voice path: at least one speaker must come out as `unknown` with a generated name. The assertion message prints the actual statuses, which is what you want when it fails.

Line 58 iterates `statuses.items()`, so `k` is the display label and `v` the status; the label must start with `unknown_voice_`, which proves the **persistent id scheme** was used and not just an empty name. Line 59's message is what made the one failure I saw while building this test readable.

```
63  def test_output_contract_fields(lab):
64      result = lab.process_audio(AUDIO / "turns_test.wav")
65      assert set(result) >= {"module", "version", "source", "speakers", "utterances", "timings"}
66      assert result["module"] == "voice_labeler"
67      assert set(result["timings"]) >= {"vad_s", "diarization_s", "stt_s", "matching_s", "realtime_factor"}
68      for s in result["speakers"]:
69          assert set(s) >= {"speaker_key", "person_id", "name", "relation", "display_label",
70                            "status", "match_score", "best_guess", "total_speech_s"}
71      for u in result["utterances"]:
72          assert set(u) >= {"id", "start", "end", "speaker_key", "person_id", "display_label",
73                            "text", "label_confidence", "overlap"}
```

The contract test — this is the one that protects **other modules**. Every field documented in MODULE_DOCS section 3.2 is asserted here, so removing or renaming a field breaks a test instead of breaking `memory_core` silently. `>=` is used on purpose: extra fields are allowed, missing ones are not.

```
76  def test_cancellation_between_stages(lab):
79      event = threading.Event()
80      event.set()
81      with pytest.raises(CancelledError):
82          lab.process_audio(AUDIO / "turns_test.wav", cancel_event=event)
```

Sets the event **before** the call, so the first cancellation check (before diarization) fires. That makes the test fast — it never runs the models — while still proving the cancellation path raises the right exception. It does not test cancelling *during* a stage, because that is not supported by design.

**What is not tested here:** the unknown-voice reuse across files, the forced speaker count, adaptive updates (off by default), and error paths. **Result measured now: 5 passed** (part of the 19 passed / 171.20 s run).

---

<!-- walkthrough file: code_walkthrough\15_run_eval.md -->

# `tests/run_eval.py` (217 lines)

**Purpose:** the honest measurement. It processes six ground-truth clips through the real pipeline and prints accuracy, how often a stranger was given a known name, the realtime factor and the peak RAM. It is the source of the numbers in MODULE_DOCS section 11.4 and of `tests/outputs/eval/report.json`.

**Imports and why:** `json` (the ground truth and the report), `statistics` (the mean RTF), `sys` (import path), `threading`/`time` (the RAM sampler and wall clock), `Path`, `psutil` (reading memory), and the pipeline.

```
33  AUDIO = ROOT / "tests" / "audio"
34  OUT = ROOT / "tests" / "outputs" / "eval"
35  ORDER = ["turns_test.wav", "short_test.wav", "stranger_test.wav",
36           "overlap_test.wav", "noisy_test.wav", "silence_test.wav"]
```

Line 35: a **fixed order**, from easy to hard, so two runs are comparable and the log reads like a story. Silence is last because it is the cheapest.

## `class RamSampler` (lines 39–66)

```
39  class RamSampler:
40      def __init__(self):
41          self.peak = 0
42          self._stop = threading.Event()
43          self._proc = psutil.Process()
44          self._thread = threading.Thread(target=self._run, daemon=True)
45
46      def _run(self):
47          while not self._stop.is_set():
48              try:
49                  rss = self._proc.memory_info().rss
50                  for child in self._proc.children(recursive=True):
51                      try:
52                          rss += child.memory_info().rss
53                      except psutil.Error:
54                          pass
55                  self.peak = max(self.peak, rss)
56              except psutil.Error:
57                  pass
58              self._stop.wait(0.1)
```

- Line 43: samples **this** process.
- Lines 50–54: **adds every child process**, because torch may spawn workers; missing them would understate the peak. A child that exits between listing and reading raises `psutil.Error`, which is ignored.
- Line 58: `Event.wait(0.1)` is a sleep that can be interrupted immediately when `__exit__` sets the event — better than `time.sleep`, which would delay shutdown by up to 0.1 s.

```
60      def __enter__(self):
61          self._thread.start()
62          return self
64      def __exit__(self, *exc):
65          self._stop.set()
66          self._thread.join(timeout=2)
```

A context manager, so `with RamSampler() as ram:` wraps exactly the processing call. `join(timeout=2)` guarantees the program cannot hang on a stuck thread.

## `overlap_share(utt, gt)` (lines 69–77)

```
69  def overlap_share(utt: dict, gt: list[dict]) -> tuple[str | None, float]:
71      span = max(1e-6, utt["end"] - utt["start"])
72      best, best_overlap = None, 0.0
73      for g in gt:
74          ov = min(utt["end"], g["end"]) - max(utt["start"], g["start"])
75          if ov > best_overlap:
76              best, best_overlap = g["speaker"], ov
77      return best, best_overlap / span
```

For each produced sentence, finds the ground-truth turn it overlaps most and returns that speaker plus **what fraction of the sentence** they cover. `max(1e-6, ...)` avoids a division by zero for a zero-length sentence. This fraction is what the evaluation uses to decide whether a sentence is scoreable at all.

## `evaluate_file(result, gt)` (lines 80–123)

```
81      by_key = {s["speaker_key"]: s for s in result["speakers"]}
82      evaluated = correct = uncertain = stranger_total = stranger_named = 0
83      skipped = 0
84      rows = []
85      for utt in result["utterances"]:
86          expected, share = overlap_share(utt, gt)
87          speaker = by_key.get(utt["speaker_key"], {})
88          predicted_name = speaker.get("name") or None
89          status = speaker.get("status")
90          if expected is None or share < 0.5:
91              skipped += 1
92              continue
```

- Lines 90–92: **the fairness rule.** A sentence that is less than 50 % covered by any single ground-truth turn (a sentence straddling a speaker change) is **skipped**, not counted as wrong. This is why the totals say "4 utterances that straddle a speaker change are excluded" — and it is stated openly rather than hidden.

```
93          evaluated += 1
94          if status == "uncertain":
95              uncertain += 1
96          ok = False
97          if expected == "stranger":
98              stranger_total += 1
99              ok = status != "identified"          # unknown or uncertain is fine
100             if status == "identified":
101                 stranger_named += 1
102         else:
103             ok = status == "identified" and predicted_name == expected
104         correct += int(ok)
```

- Lines 97–101: for a stranger, **anything except a known name counts as correct** — "unknown" and "uncertain" both protect the patient. `stranger_named` counts the dangerous case separately, which is why the report can say "4 of 8 stranger utterances were wrongly named".
- Line 103: for a real person, the name must match exactly, and the status must be `identified` (an "uncertain" guess does not count as correct).

```
105         rows.append({"start": ..., "end": ..., "text": ..., "expected": expected,
109                    "predicted": utt["display_label"], "status": status,
111                    "score": speaker.get("match_score"), "ok": ok, "overlap": utt["overlap"]})
```

Every sentence is recorded with its verdict, so `scripts/show_eval.py` can print exactly what went wrong where — the audit trail behind every number.

## `main()` (lines 126–217)

```
128     db = ROOT / "tests" / "eval.db"
129     if db.exists():
130         db.unlink()
132     base = Config.load()
133     base.set("storage.db_path", str(db))
134     base.set("storage.output_dir", str(OUT))
135     base.set("logging.file", str(ROOT / "tests" / "eval.log"))
136     cfg_path = ROOT / "tests" / "eval_config.yaml"
137     base.save(cfg_path)
```

- Lines 128–130: **deletes the old evaluation database first**, so each run starts from zero unknown voices and the numbers are comparable.
- Lines 132–137: writes the modified config next to the outputs, which also documents exactly what settings produced the numbers.

```
139     lab = VoiceLabeler(cfg_path)
141     load_times = lab.preload()
144     enroll = {}
145     for name, relation, clip in [("ami", "self", AUDIO / "enroll_ami.wav"), ("nik", "friend of ami", AUDIO / "enroll_nik.wav")]:
149         enroll[name] = lab.enroll(name, relation, clip)
```

Line 141 loads the models **before** the timer starts, so the reported RTF measures processing, not model loading — and `load_times` is reported separately.

```
157     for fname in ORDER:
159         with RamSampler() as ram:
160             t0 = time.perf_counter()
161             result = lab.process_audio(path, output_path=OUT / f"{path.stem}.json")
162             wall = time.perf_counter() - t0
164         metrics = evaluate_file(result, gt_all.get(fname, []))
165         duration = result["source"]["duration_s"]
166         metrics.update({"duration_s": duration, "wall_s": round(wall, 2),
168                        "realtime_factor": round(wall / duration, 2) if duration else 0.0,
169                        "stage_rtf": result["timings"]["realtime_factor"],
170                        "peak_ram_mb": round(ram.peak / 1e6, 1),
171                        "speakers": [{k: s[k] for k in ("speaker_key", "display_label", "status", "match_score", "total_speech_s")} for s in result["speakers"]],
177                        "n_utterances": len(result["utterances"]),
178                        "n_overlap_flagged": sum(1 for u in result["utterances"] if u["overlap"]),
179                        "errors": result["errors"]})
```

- Lines 159–162: the sampler wraps **only** the processing call.
- Line 169: two RTFs are kept — `realtime_factor` (wall clock, including hashing and JSON writing) and `stage_rtf` (the module's own number). They should be nearly equal; a big gap would mean time is spent outside the pipeline.
- Line 170: `ram.peak` is in **bytes**, divided by 1e6 → "MB" in the decimal sense (so slightly larger numbers than MiB).
- Lines 195–196: prints a per-speaker summary, which is where the real numbers in MODULE_DOCS came from.

```
198     report["totals"] = {
199         "evaluated_utterances": tot_eval, "correct": tot_correct,
201         "accuracy": (tot_correct / tot_eval) if tot_eval else None,
202         "stranger_utterances": tot_stranger, "stranger_wrongly_named": tot_named,
204         "mean_realtime_factor": round(statistics.mean(rtfs), 2) if rtfs else None,
205         "max_peak_ram_mb": max(rams) if rams else None,
206         "model_load_s": {k: round(v, 1) for k, v in load_times.items()},
207     }
208     (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
```

`max_peak_ram_mb` (not the mean) is reported because the budget question is "what is the worst case". Everything is written to `report.json`, which is the file other documents quote.

**Measured result (earlier today):** 37/46 = 80.4 %, 4 of 8 stranger utterances wrongly named, mean RTF 1.85, max peak RAM 2.6 GB, load times `{diarization: 17.7, embedding: 0.5, whisper: 1.9}`.

**What it does not measure:** CPU utilisation, disk I/O, accuracy per word (only per sentence label), or anything about a file longer than 23 s.

---

<!-- walkthrough file: code_walkthrough\16_smoke_cli.md -->

# `tests/smoke_cli.py` (99 lines)

**Purpose:** an end-to-end test of the **command line** — the way a human or another program will really use the module. It found two real bugs (the CLI ignoring `--out`, and `render` treating the transcript path as a config path), which is why it exists.

**Imports and why:** `json` (reading the transcripts), `subprocess` (running the CLI as a separate process, which is how it will be used), `sys`, `time` (polling for the background job), `Path`.

```
14  ROOT = Path(__file__).resolve().parent.parent
15  PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
16  AUDIO = ROOT / "tests" / "audio"
17  OUT = ROOT / "tests" / "outputs" / "smoke"
```

Line 15 hard-codes the virtual environment's interpreter — the script only works on a machine with `.venv` in that place (**fragile, but intentional**: it guarantees the child uses the right packages).

```
22  def run(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
23      return subprocess.run(
24          [PY, "-m", "voice_labeler", *args],
25          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
26      )
```

One helper for every CLI call: runs in the project folder, captures both streams as text with an explicit encoding (Windows would otherwise use cp1252 and mangle names), and kills the child after 10 minutes.

```
29  def check(name: str, ok: bool, detail: str = "") -> None:
30      results.append((name, ok, detail))
31      print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
```

Collects results so the script can exit non-zero if anything failed — it is a test, not a demo.

## The checks

```
36      p = run("list-people")
37      check("list-people", p.returncode == 0 and "p_ami" in p.stdout, ...)
38      p = run("calibrate")
39      check("calibrate", p.returncode == 0 and "same_speaker" in p.stdout, ...)
```

Two read-only commands first: cheap, and they prove the database and the config are usable before anything expensive happens.

```
42      transcript = OUT / "smoke_stranger.json"
43      p = run("process", str(AUDIO / "stranger_test.wav"), "--out", str(transcript))
44      ok = p.returncode == 0 and transcript.exists()
45      data = json.loads(transcript.read_text(encoding="utf-8")) if ok else {}
46      unknown = [s for s in data.get("speakers", []) if s["status"] == "unknown" and s["name"]]
47      check("process stranger -> unknown voice", ok and bool(unknown), ...)
```

Line 43 is the regression test for bug #1: before the fix, `--out` was parsed but never passed on, so the file was written to `outputs\` with a timestamped name and this check failed. Line 46 also requires a non-empty `name`, which distinguishes a real `unknown_voice_N` from a speaker that had no usable voiceprint.

```
49      if unknown:
50          pid = unknown[0]["person_id"]
51          p = run("rename", pid, "--name", "sarah", "--relation", "daughter of ami")
52          check("rename", p.returncode == 0 and "sarah (daughter of ami)" in p.stdout, ...)
54          p = run("render", str(transcript))
55          relabelled = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip().startswith("{") else {}
56          labels = {u["display_label"] for u in relabelled.get("utterances", [])}
57          check("render old transcript with new name", "sarah (daughter of ami)" in labels, ...)
```

- Line 51: names the stranger "sarah" — the exact story the prompt describes for the family portal.
- Line 54: `render` on the **old** file. This is bug #2's regression test: the old version passed the transcript path to `VoiceLabeler()`, which tried to read it as YAML and crashed.
- Line 55: parses stdout only if it looks like JSON, so a crash becomes a clean FAIL instead of a stack trace.

```
61      p = run("delete", pid, "--yes")
62      check("delete person", p.returncode == 0 and '"deleted": true' in p.stdout, ...)
63      p = run("list-people")
64      check("deleted person is gone", "sarah" not in p.stdout)
```

Deletion is checked twice: the command succeeds, **and** the name is gone from the listing. The string match `'"deleted": true'` depends on `json.dumps` spacing (indent=2 puts a space after the colon) — fragile, but it works and would fail loudly if the output format changed.

```
67      bg_json = OUT / "smoke_bg.json"
68      cancel_flag = OUT / "never.flag"
69      p = run("process", str(AUDIO / "turns_test.wav"), "--out", str(bg_json), "--background", "--cancel-file", str(cancel_flag))
70      started = p.returncode == 0 and "started in background" in p.stdout
71      deadline = time.time() + 300
72      while time.time() < deadline and not bg_json.exists():
73          time.sleep(2)
74      check("background process writes JSON", started and bg_json.exists(), bg_json.name)
```

- Line 69: the cancel flag is named `never.flag` and is never created, so the job runs to completion.
- Lines 71–73: polls every 2 s for up to 5 minutes — a busy-wait, but simple and adequate. The turns clip takes about a minute.
- This is the only test that proves the **detached** process really works and writes its file without a parent watching.

```
78      flag = OUT / "stop.flag"
79      flag.write_text("stop", encoding="utf-8")
80      t0 = time.time()
81      p = run("process", str(AUDIO / "turns_test.wav"), "--cancel-file", str(flag), "--out", str(OUT / "cancelled.json"))
82      flag.unlink(missing_ok=True)
83      check("cancel before first stage", p.returncode == 130 and "cancelled" in (p.stdout + p.stderr), f"exit={p.returncode} in {time.time() - t0:.1f}s")
84      check("cancelled run wrote no JSON", not (OUT / "cancelled.json").exists())
```

- Line 79: the flag exists **before** the run, so the first cancellation check (before diarization) fires — the run is fast, which is why the whole script takes a couple of minutes rather than five.
- Line 83: checks the exit code **and** the message; the detail string reports how long it took, which shows the cancellation was quick.
- Line 84: the important half — **a cancelled run must not leave a partial JSON**, because another module might pick it up. This is the observable promise of MODULE_DOCS section 6.1.
- Line 82: the flag is removed even if the check fails, so a rerun is not immediately cancelled.

```
92      failed = [r for r in results if not r[1]]
93      print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
94      return 1 if failed else 0
```

Exit code 1 if anything failed, so it can be used in a script.

**Requires:** `voice_labeler.db` with ami and nik already enrolled, and the models cached. **Measured earlier today: 10/10 checks passed.** **Not run while writing this document.**

**What it does not test:** the error paths (a bad person id, a missing file), `preload`, `--background-log`, and two background jobs at once.

---

<!-- walkthrough file: code_walkthrough\17_make_test_audio.md -->

# `tests/make_test_audio.py` (110 lines)

**Purpose:** builds the six evaluation clips **with exact ground-truth timings**. Each dialogue turn was synthesised as its own file first, so when a turn is placed into a clip its start and end are known to the sample — the evaluation compares the module against that, not against the module's own diarization.

**Imports and why:** `json` (writing `ground_truth.json`), `Path`, `numpy` (assembling and mixing), `soundfile` (reading and writing WAVs). `scipy.signal.resample_poly` is imported inside `load()` because it is only needed for a non-16 kHz input.

**Who calls it:** a human, once, before `run_eval.py`. It writes into `tests/audio/`.

```
24  SR = 16_000
25  AUDIO = Path(__file__).resolve().parent / "audio"
26  TURNS = AUDIO / "turns"
27  GAP = 0.8
28  LEAD = 0.4
```

- Line 24: 16 kHz, matching what the module uses internally.
- Line 27: **0.8 s of silence between turns** — larger than `utterances.max_gap_s` (0.6), so each turn must come out as separate sentences.
- Line 28: 0.4 s of silence at the start, so a turn does not begin at time 0 (a small realism detail).

## `load(path)` (lines 31–42)

```
31  def load(path: Path) -> np.ndarray:
32      data, sr = sf.read(str(path), dtype="float32", always_2d=False)
33      if data.ndim > 1:
34          data = data.mean(axis=1)
35      if sr != SR:
38          g = gcd(sr, SR)
41          data = resample_poly(data, SR // g, sr // g).astype(np.float32)
42      return np.asarray(data, dtype=np.float32)
```

Reads a turn, mixes to mono, resamples to 16 kHz with the same gcd trick as `audio._resample`. The turn files came from a TTS service at 24 kHz, so line 35's branch is the one that runs.

## `silence(seconds)` (lines 45–46)

```
45  def silence(seconds: float) -> np.ndarray:
46      return np.zeros(int(seconds * SR), dtype=np.float32)
```

Digital silence, which is what makes the "gap" boundaries exact.

## `assemble(items)` (lines 49–60)

```
49  def assemble(items: list[tuple[str, str]]) -> tuple[np.ndarray, list[dict]]:
51      parts: list[np.ndarray] = [silence(LEAD)]
52      t = LEAD
53      truth: list[dict] = []
54      for speaker, clip in items:
55          audio = load(TURNS / f"{clip}.wav") if (TURNS / f"{clip}.wav").exists() else load(AUDIO / f"{clip}.wav")
56          parts.append(audio)
57          truth.append({"start": round(t, 3), "end": round(t + len(audio) / SR, 3), "speaker": speaker})
58          parts.append(silence(GAP))
59          t += len(audio) / SR + GAP
60      return np.concatenate(parts), truth
```

- Line 51–52: the running clock `t` starts after the lead-in silence.
- Line 55: a turn can come from `turns\` or straight from `audio\` (the stranger clip lives there), so both layouts work.
- Line 57: the ground truth is written **as the audio is placed**, using the same `t` — so the truth can never drift from the audio.
- Line 59: advance by the clip length plus the gap. Every subsequent turn's timings are therefore exact.

## `save(path, audio)` (lines 63–65)

```
63  def save(path: Path, audio: np.ndarray) -> None:
64      sf.write(str(path), audio, SR, subtype="PCM_16")
65      print(f"wrote {path.name}: {len(audio) / SR:.2f}s")
```

16-bit PCM, which is what a phone recording would be; the printed duration is the cross-check that appears in MODULE_DOCS section 11.4.

## `main()` — the six clips (lines 68–109)

```
71      dialogue = [("ami", "ami_1"), ("nik", "nik_1"), ("ami", "ami_2"),
72                  ("nik", "nik_2"), ("ami", "ami_3"), ("nik", "nik_3")]
73      turns, truth["turns_test.wav"] = assemble(dialogue)
74      save(AUDIO / "turns_test.wav", turns)
```

**turns_test.wav** — the baseline: six alternating turns, both people enrolled.

```
76      stranger, truth["stranger_test.wav"] = assemble([("ami", "ami_1"), ("stranger", "stranger"), ("nik", "nik_1")])
77      save(AUDIO / "stranger_test.wav", stranger)
```

**stranger_test.wav** — a voice nobody enrolled between two enrolled ones.

```
80      stranger_voice = load(AUDIO / "stranger.wav")[: int(12 * SR)]
81      mixed = turns.copy()
82      start = int(3.0 * SR)
83      end = min(len(mixed), start + len(stranger_voice))
84      mixed[start:end] = np.clip(mixed[start:end] + 0.9 * stranger_voice[: end - start], -1, 1)
86      truth["overlap_test.wav"] = truth["turns_test.wav"] + [{"start": 3.0, "end": round(end / SR, 3), "speaker": "stranger"}]
```

- Line 80: only the first 12 s of the stranger clip are used, so the overlap does not cover the whole file.
- Line 81: `.copy()` so the clean turns are not modified.
- Line 84: the stranger is **added** on top of the two-speaker conversation at 0.9 amplitude, then clipped to avoid overflow. This creates genuine simultaneous speech.
- Line 86: the ground truth gains a stranger turn that **overlaps** the ami/nik turns — the evaluator's `overlap_share` then treats sentences whose majority belongs to a different speaker as skipped.

```
88      rng = np.random.default_rng(7)
89      speech_rms = float(np.sqrt(np.mean(turns ** 2)))
90      snr_db = 10.0
91      noise_rms = speech_rms / (10 ** (snr_db / 20))
92      noise = rng.normal(0, noise_rms, len(turns)).astype(np.float32)
93      save(AUDIO / "noisy_test.wav", np.clip(turns + noise, -1, 1))
```

- Line 88: a **fixed seed**, so the noisy clip is identical on every machine — a requirement for comparable numbers.
- Lines 89–91: white noise scaled so that the speech-to-noise ratio is 10 dB. The formula: noise RMS = speech RMS / 10^(SNR/20), because 20·log10(amplitude ratio) = dB.
- Line 93: the same ground truth as `turns_test.wav`, since only noise was added.

```
96      short, truth["short_test.wav"] = assemble([("ami", "ami_short"), ("nik", "nik_short"), ("ami", "ami_short")])
97      save(AUDIO / "short_test.wav", short)
99      silence_clip = silence(4.0)
100     save(AUDIO / "silence_test.wav", silence_clip)
101     truth["silence_test.wav"] = []
```

- Line 96: three sub-second utterances — the `min_speech_s` rule should make them `uncertain`.
- Lines 99–101: pure silence with an **empty** ground truth, which the evaluator reads as "no correct answer to compare against" (`expected is None` → skipped), so the accuracy is undefined and only the timing matters.

```
103     with open(AUDIO / "ground_truth.json", "w", encoding="utf-8") as fh:
104         json.dump(truth, fh, indent=2)
```

One JSON file keyed by clip name, each value a list of `{start, end, speaker}` — the format `run_eval.py:152` and `scripts/probe_turns.py:26` read.

**What it writes:** six WAVs plus `ground_truth.json` in `tests/audio/`. **What it requires:** the turn files in `tests/audio/turns/` (from the cloud TTS) and `tests/audio/stranger.wav`. **Not deterministic** in the sense that the TTS turn files cannot be regenerated from this script alone — they were made by an external service (see the change log in MODULE_DOCS 17.2).

---

<!-- walkthrough file: code_walkthrough\18_make_local_tts_audio.md -->

# `tests/make_local_tts_audio.py` (50 lines)

**Purpose:** builds the **local-TTS** test material: two enrolment clips and one 8-turn conversation with **three** distinct Kokoro voices, plus its ground truth. This is the audio behind MODULE_DOCS section 11.3 and `LOCAL_TTS_E2E_REPORT.md`.

**Imports and why:** `json`, `time` (total synthesis time), `numpy` and `soundfile` (arrays and WAV), `kokoro.KPipeline` (the TTS model).

**Who calls it:** a human, once. It needs `kokoro` installed (optional dependency) and writes into `tests/audio_local/`. **Requires the folder to exist** — `sf.write` does not create directories, which is exactly the error I hit on the very first run.

```
11  SR = 24000
12  OUT = "tests/audio_local"
13  PIPES = {}
14  def say(text, voice):
15      if voice[0] not in PIPES:
16          PIPES[voice[0]] = KPipeline(lang_code=voice[0])
17      return np.concatenate([a for _, _, a in PIPES[voice[0]](text, voice=voice)])
```

- Line 11: Kokoro outputs 24 kHz, unlike the 16 kHz the module uses — the module resamples on load, which also exercises that code path.
- Lines 13–16: one `KPipeline` **per language code** (`af_*` → `a`, `bm_*` → `b`), cached, because loading a pipeline takes a second or two.
- Line 17: the generator yields `(graphemes, phonemes, audio)` triples; only the audio is kept, and the chunks of a long text are concatenated into one array.

```
20  ENROLL = {
21      "ami": ("af_heart", "Hello, my name is ami. I am the person who lives here, ..."),
22      "nik": ("am_michael", "Hello, my name is nik and I am a friend of ami. ..."),
23  }
```

Two long paragraphs (~60 words each) so each clip has 15–17 s of speech, comfortably above the 10 s recommendation. The texts are written in character — the memory aid's patient and her friend — because the enrolment clip is also a realistic sample of the words the system will hear.

```
24  SCRIPT = [
25      ("ami", "af_heart", "Good morning, Nik. I slept well last night and I feel ready for the day."),
...
30      ("stranger", "bm_george", "Excuse me, I am looking for the community centre. Is it on this street?"),
...
32  ]
```

Eight lines: ami and nik alternate for five turns, a **third voice** (`bm_george`, British male — deliberately very different from the two American voices) interrupts, then nik and ami answer. The stranger is **never enrolled**, which is the point of the test.

```
34  GAP = 0.6
35  t0 = time.perf_counter()
36  for name, (voice, text) in ENROLL.items():
37      sf.write(f"{OUT}/enroll_{name}.wav", say(text, voice), SR, subtype="PCM_16")
```

Line 34: 0.6 s gaps — deliberately **equal** to `utterances.max_gap_s`, so the turn separation is a genuine test rather than a comfortable margin.

```
38  convo, cursor, turns = np.zeros(int(0.5 * SR), np.float32), 0.5, []
39  for i, (spk, voice, text) in enumerate(SCRIPT):
40      a = say(text, voice)
41      sf.write(f"{OUT}/turn_{i}_{spk}.wav", a, SR, subtype="PCM_16")
42      convo = np.concatenate([convo, a, np.zeros(int(GAP * SR), np.float32)])
43      turns.append({"turn": i, "speaker": spk, "start_s": round(cursor, 2),
44                    "end_s": round(cursor + len(a) / SR, 2), "text": text})
45      cursor += len(a) / SR + GAP
```

- Line 38: 0.5 s lead-in and a running `cursor`, the same approach as `make_test_audio.assemble`.
- Line 41: each turn is also saved separately, so a single turn can be inspected or reused.
- Line 42: `np.concatenate` in a loop is O(n²) in memory copying, which is irrelevant at 40 s but would be slow for a long script.
- Lines 43–45: ground truth written **as the audio is assembled**, with `start_s`/`end_s` (note the different key names from `tests/audio/ground_truth.json`, which uses `start`/`end` — a real inconsistency between the two generators; each consumer knows its own format).

```
46  sf.write(f"{OUT}/convo.wav", convo, SR, subtype="PCM_16")
47  gt = {"generated_by": "hexgrad/Kokoro-82M via kokoro 0.9.4, local CPU", "gap_s": GAP,
48        "duration_s": round(len(convo) / SR, 2), "turns": turns}
49  json.dump(gt, open(f"{OUT}/ground_truth.json", "w"), indent=2)
50  print(...)
```

Line 47: the file records **which model and version made it** — essential honesty for a synthetic test set. Line 49 uses `open(...)` without a context manager (a small style flaw; the file is closed at process exit). The final lines print the conversation table that appears in `LOCAL_TTS_E2E_REPORT.md` section 2.

**Measured:** the whole script (two enrolment clips plus eight turns, all synthesised on the CPU) took well under a minute; the resulting `convo.wav` is 40.30 s and its SHA-256 is `e94a529a1020…`.

**Weakness of the material itself:** Kokoro voices are cleaner than any real room recording, so the numbers are an upper bound — stated at the top of the E2E report.

---

<!-- walkthrough file: code_walkthrough\19_setup_env.md -->

# `scripts/setup_env.ps1` (18 lines)

**Purpose:** creates the virtual environment and installs everything, then prints a version report. This is the script that actually built this laptop's `.venv` (its output is in `scripts/setup.log`, 368 lines).

**Who calls it:** a human, once, from PowerShell. It is **not** used by the module or the tests.

```
1  $ErrorActionPreference = "Continue"
2  $root = "C:\Users\LENOVO\Desktop\project\manus\voice-system"
3  $py = "C:\Users\LENOVO\AppData\Local\Programs\Python\Python312\python.exe"
4  $venvPy = Join-Path $root ".venv\Scripts\python.exe"
```

- Line 1: **`Continue`, not `Stop`** — a failing pip command does not abort the script, so you see every error at once. The trade-off is that the script can "succeed" overall while an install failed; read the log.
- Lines 2–3: **hard-coded paths of this laptop** (fragile, must be edited on any other machine).
- Line 4: the venv interpreter.

```
6  Write-Host "=== [1/5] Creating venv ==="
7  if (-not (Test-Path $venvPy)) {
8      & $py -m venv (Join-Path $root ".venv")
9  }
10 & $venvPy --version
```

Line 7 makes it **idempotent**: an existing venv is reused rather than rebuilt, which matters because rebuilding would throw away 5 GB of torch.

```
12 Write-Host "=== [2/5] Upgrading pip ==="
13 & $venvPy -m pip install --upgrade pip setuptools wheel
```

A current pip is needed because older versions cannot resolve the newer wheel tags for torch/numpy on Python 3.12.

```
15 Write-Host "=== [3/5] Installing CPU torch + torchaudio ==="
16 & $venvPy -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
```

**The most important line in the file.** Without `--index-url .../cpu`, pip installs the CUDA build: about 2.5 GB of GPU libraries that are useless here and that can fail on a machine without the CUDA runtime. Note that this line is **not pinned** — it installs whatever is current (here 2.15.0+cpu), whereas `requirements.txt` pins exact versions.

```
18 Write-Host "=== [4/5] Installing pyannote.audio, faster-whisper and helpers ==="
19 & $venvPy -m pip install "pyannote.audio>=4.0.0" faster-whisper soundfile pyyaml psutil scipy scikit-learn hf_xet python-dateutil
```

Also **not pinned** (`>=4.0.0`), which is why the actual versions are recorded in `requirements.txt` and in the `download_report.json` produced by `download_models.py`. `scikit-learn` and `python-dateutil` are pulled in as convenience extras — pyannote and faster-whisper need them indirectly, so installing them explicitly avoids a resolver surprise. `hf_xet` enables the fast Xet download backend for Hugging Face.

```
21 Write-Host "=== [5/5] Version report ==="
22 & $venvPy -c "import torch, torchaudio; print('torch', torch.__version__, 'cuda', torch.cuda.is_available()); import pyannote.audio; print('pyannote.audio', pyannote.audio.__version__); import faster_whisper; print('faster_whisper', faster_whisper.__version__); import ctranslate2; print('ctranslate2', ctranslate2.__version__)"
24 Write-Host "=== SETUP DONE (exit code $LASTEXITCODE) ==="
```

Line 22 prints the four versions that matter for compatibility, plus `cuda` — on this machine `False`, which is the proof that everything runs on the CPU. Line 24 prints the exit code of the **last** command only.

**Not done by this script:** installing ffmpeg, accepting the model licence, setting `HF_TOKEN`, or downloading the models (that is `download_models.py`). Those are the four manual steps in MODULE_DOCS section 5.1–5.3.

---

<!-- walkthrough file: code_walkthrough\20_download_models.md -->

# `scripts/download_models.py` (111 lines)

**Purpose:** a one-time script that downloads the three models **and** writes an introspection report of their real API. It exists because the module was written against pyannote 4.2, whose output object and parameter system differ from the older versions most tutorials show — the report (`scripts/download_report.json`) is what the module was written against instead of guesswork.

**Imports and why:** `json` (the report), `os` (the token), `sys`, `time`, `torch`. `pyannote.audio` and `faster_whisper` are imported inside `main()` so the version report can be built even if one of them is broken.

```
19  def get_token() -> str | None:
20      for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
21          v = os.environ.get(key)
22          if v:
23              return v.strip()
24      return None
```

A **copy** of `models.hf_token()` rather than an import, so the script works before the package is importable and cannot be broken by a change in the module. It never prints the token — only whether one was found.

```
28      report: dict = {"versions": {}, "pipeline": {}, "embedding": {}, "whisper": {}}
32      report["versions"] = {"pyannote.audio": ..., "faster_whisper": ..., "torch": torch.__version__}
37      token = get_token()
38      print(f"[download] HF token found: {bool(token)}", flush=True)
39      if not token:
40          print("[download] ERROR: no HF token in environment", flush=True)
41          return 2
```

Lines 38–41: the token is required **before** anything else, because the diarization model is gated. Exit code 2 marks a setup problem rather than a crash. `flush=True` keeps the progress visible when output is redirected to a log.

```
46      t0 = time.time()
47      pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-community-1", token=token)
50      report["pipeline"]["class"] = type(pipeline).__name__
51      for attr in ("parameters", "default_parameters"):
52          try:
53              val = getattr(pipeline, attr, None)
54              if callable(val): val = val()
56              report["pipeline"][attr] = {k: str(v) for k, v in dict(val or {}).items()}
57          except Exception as exc:
58              report["pipeline"][attr] = f"<error: {exc!r}>"
```

- Line 47: the download itself (about 62 MB plus dependencies).
- Lines 51–58: dumps the pipeline's parameter tree, handling both a method and an attribute and stringifying every value (the values are nested dicts of floats). A failure is recorded **in the report**, not raised — introspection must not stop the download.

```
59      report["pipeline"]["attrs"] = [a for a in dir(pipeline) if not a.startswith("__")]
62      report["pipeline"]["call_signature"] = str(inspect.signature(pipeline.__call__))
63      report["pipeline"]["instantiate_signature"] = str(inspect.signature(pipeline.instantiate))
65      report["pipeline"]["has_speaker_embedding"] = hasattr(pipeline, "_speaker_embedding") or hasattr(pipeline, "speaker_embedding")
66      for attr in ("_speaker_embedding", "speaker_embedding", "_segmentation", "segmentation", "_clustering", "clustering"):
67          obj = getattr(pipeline, attr, None)
68          if obj is not None:
69              report["pipeline"][attr] = f"{type(obj).__name__}"
```

- Lines 62–63: the **call signatures** — this is how `pipeline(audio_dict, **kwargs)` and `pipeline.instantiate({...})` in `models.py` were confirmed rather than guessed.
- Lines 65–69: the sub-model attributes, which answered the key question "does the pipeline expose its own embedding model?" The answer here was no (it is a config dict), which is why `embedding.model` is configured separately.

```
74      t0 = time.time()
77      try:
78          emb_model = Model.from_pretrained("pyannote/wespeaker-voxceleb-resnet34-LM", token=token)
81          report["embedding"]["model"] = "pyannote/wespeaker-voxceleb-resnet34-LM"
82      except Exception as exc:
83          report["embedding"]["wespeaker_error"] = repr(exc)
84          emb_model = Model.from_pretrained("pyannote/embedding", token=token)
86      emb_inference = Inference(emb_model, window="whole", device=torch.device("cpu"))
87      probe = torch.zeros(1, 16000 * 3)
88      vec = emb_inference({"waveform": probe, "sample_rate": 16000})
89      report["embedding"]["dim"] = int(vec.shape[0])
```

- Lines 77–85: the same primary-then-fallback logic as `models.py`, here also recording why the primary failed.
- Lines 87–89: a **3-second probe of silence** to measure the output dimension (256) without needing real audio. That number is what the module's comments and the database `dim` column refer to.

```
94      t0 = time.time()
97      wm = WhisperModel("small", device="cpu", compute_type="int8")
98      del wm
99      report["whisper"] = {"model": "small", "load_s": round(time.time() - t0, 1)}
```

Downloads Whisper small and immediately frees it — the download is the point, the timing is a bonus. `del wm` does not guarantee the memory is returned, but the process exits right after.

```
102     out = os.path.join(os.path.dirname(__file__), "download_report.json")
103     with open(out, "w", encoding="utf-8") as fh:
104         json.dump(report, fh, indent=2)
```

The report next to the script. **Never contains the token**, only `bool(token)`.

**Measured (from `download_report.json`):** pipeline download and load 17.7 s, embedding dim 256, Whisper small loaded in 1.9 s on the second run. **Known failure mode:** without the licence accepted, `from_pretrained` raises `GatedRepoError`/401 and the script exits with a traceback (the download was refused in the first attempt on this machine, before the licence was accepted).

---

<!-- walkthrough file: code_walkthrough\21_tts_local.md -->

# `scripts/tts_local.py` (117 lines)

**Purpose:** a small command-line wrapper around **local Kokoro-82M** text-to-speech. It has two jobs: making the test material, and the final step of the end-to-end test — reading a finished transcript aloud, announcing each speaker before their words.

It is **not** part of the module: `voice_labeler` never imports it, and the module works without `kokoro` installed.

**Imports and why:** `argparse`, `json`, `time`, `pathlib.Path`, `numpy`, `soundfile`. `kokoro.KPipeline` is imported inside the class, so `--help` works without the package.

```
20  SAMPLE_RATE = 24_000
21  DEFAULT_VOICES = {"ami": "af_heart", "nik": "am_michael", "stranger": "bm_george", "narrator": "af_bella"}
22  VOICE_LANG = {"af": "a", "am": "a", "bf": "b", "bm": "b", "ef": "e", ...}
```

- Line 20: Kokoro's native rate.
- Line 21: the mapping from **people** to **voices** used by the test; `narrator` is the fallback for any label not in the map (for example a renamed person).
- Line 22: Kokoro chooses a pipeline by the **first letter** of the voice name (the language), which is why one pipeline is cached per letter.

## `class KokoroTTS` (lines 25–57)

```
27      def __init__(self):
28          self._pipelines: dict[str, object] = {}
29          self.load_time_s: float | None = None
31      def _pipeline(self, voice: str):
32          from kokoro import KPipeline
34          lang = VOICE_LANG.get(voice[:2], "a")
35          if lang not in self._pipelines:
36              t0 = time.perf_counter()
37              self._pipelines[lang] = KPipeline(lang_code=lang)
38              self.load_time_s = (self.load_time_s or 0.0) + time.perf_counter() - t0
39          return self._pipelines[lang]
```

- Line 34: `voice[:2]` is the prefix (`af`, `bm`); an unknown prefix defaults to American English rather than crashing.
- Lines 35–38: lazy loading per language, with the load time accumulated so the report can show the cost.

```
41      def synth(self, text, voice="af_heart", speed=1.0) -> np.ndarray:
42          pipeline = self._pipeline(voice)
43          chunks = []
44          for _, _, audio in pipeline(text, voice=voice, speed=speed):
45              chunks.append(np.asarray(audio, dtype=np.float32))
46          if not chunks:
47              return np.zeros(0, dtype=np.float32)
48          return np.concatenate(chunks)
```

- Line 44: Kokoro splits a long text into chunks (by sentence, roughly) and yields `(graphemes, phonemes, audio)`; the whole text is consumed here, so the work happens inside the loop.
- Lines 46–47: empty text gives an empty array instead of a `ValueError` from `concatenate`.

```
50      def save(self, audio, path) -> Path:
51          path = Path(path)
52          path.parent.mkdir(parents=True, exist_ok=True)
53          sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
54          return path
```

Line 52 creates the folder — the lesson from the first failed run, where `soundfile` refused to write into `tests/audio_local/` because it did not exist.

## `narrate_transcript(tts, transcript, voices, gap_s=0.5)` (lines 60–78)

```
61      parts = [np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)]
62      log = []
63      for utt in transcript.get("utterances", []):
64          label = utt.get("display_label") or "unknown"
65          voice = voices.get(label, voices.get("narrator", "af_bella"))
66          said = f"{label} says. {utt['text']}"
67          t0 = time.perf_counter()
68          audio = tts.synth(said, voice=voice)
69          log.append({"utterance_id": ..., "label": label, "voice": voice, "text": said,
71                      "audio_s": ..., "synth_s": ...})
73          parts.append(audio)
74          parts.append(np.zeros(int(gap_s * SAMPLE_RATE), dtype=np.float32))
75      return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32), log
```

- Line 61: a small lead-in so the file does not start abruptly.
- Line 64: the **label as produced by the module**, not the ground truth — so the read-back is an honest rendering, including the module's mistakes.
- Line 65: an unknown label (a renamed person, `"unknown"`) falls back to the narrator voice instead of failing.
- Line 66: the announcement, e.g. `"nik (friend of ami) says. That is good to hear."`.
- Lines 73–74: audio plus a gap, so the next announcement does not run into the previous sentence.

## `main()` (lines 81–117)

```
83      parser.add_argument("--voice", default="af_heart")
84      parser.add_argument("--text")
85      parser.add_argument("--script", help="JSON list of {speaker, text}")
86      parser.add_argument("--transcript", help="voice_labeler transcript JSON to read aloud")
87      parser.add_argument("--voices", default=json.dumps(DEFAULT_VOICES), ...)
88      parser.add_argument("--out", required=True)
89      parser.add_argument("--speed", type=float, default=1.0)
```

Three mutually exclusive modes: `--text` (one phrase), `--script` (a list of lines) and `--transcript` (read a real transcript). `--out` is the only required argument. `--voices` is a JSON string rather than a file so a one-off remapping needs no temporary file.

```
93      if args.transcript:
94          data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
95          audio, log = narrate_transcript(tts, data, voices)
96          meta = {"mode": "transcript", "utterances": log}
97      elif args.script:
98          script = json.loads(Path(args.script).read_text(encoding="utf-8"))
...
106         meta = {"mode": "script", "lines": log}
107     else:
108         audio = tts.synth(args.text or "", voice=args.voice, speed=args.speed)
109         meta = {"mode": "text", "voice": args.voice}
```

- Lines 93–96: the read-back mode; the per-utterance log records which voice said which text and how long it took.
- Lines 97–106: the script mode, with a 0.3 s gap between lines (used to make the individual turn clips).
- Lines 107–109: the single-phrase mode used for the very first smoke test.

```
111     tts.save(audio, args.out)
112     meta.update({"model": "hexgrad/Kokoro-82M (kokoro 0.9.4)", "out": ..., "duration_s": ..., "wall_s": ..., "load_s": ...})
116     print(json.dumps(meta, indent=2, ensure_ascii=False))
```

Line 112 records the exact model string, so every generated file carries its provenance in the printed report.

**Measured:** the smoke phrase produced 3.42 s of audio; the 14-utterance read-back produced 64.8 s (`tests/outputs_local/readback.wav`).

**Notes:** the module string is hard-coded to the version installed here (`kokoro 0.9.4`); on another machine it would be wrong — it should be read from `importlib.metadata.version("kokoro")`. Flagged, not fixed.

---

<!-- walkthrough file: code_walkthrough\22_probe_api.md -->

# `scripts/probe_api.py` (68 lines)

**Purpose:** a throw-away investigation script that answered "what does the installed pyannote 4.2 actually return?" before the module was written against it. It is kept because every design decision in `models.py` and `pipeline.py` traces back to its output.

**Imports:** `os`, `sys` (path), `time`, `numpy`, `torch`, and the module's own `load_audio`, `Config`, `ModelManager`. Line 9 puts the project root on `sys.path` so it can run as `python scripts\probe_api.py`.

```
15  cfg = Config.load()
16  mm = ModelManager.get(cfg)
17  pipe = mm.pipeline()
19  print("pipeline.embedding type:", type(getattr(pipe, "embedding", None)).__name__)
20  emb_attr = getattr(pipe, "embedding", None)
21  for a in ("model", "window", "device", "min_num_samples"):
22      if emb_attr is not None and hasattr(emb_attr, a):
23          print(f"  embedding.{a}:", str(getattr(emb_attr, a))[:120])
```

- Line 17: loads (and downloads) the diarization pipeline through the module's own manager, which also proves the manager works.
- Lines 19–23: inspects `pipe.embedding`. The answer here was that it is a **config dict**, not a model object — the single most important finding, because it meant the module needed its own embedding model (`embedding.model`).

```
25  wav_path = r"C:\Users\LENOVO\...\tests\audio\convo_ami_nik.wav"
26  audio, sr = load_audio(wav_path)
30  out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
32  print("output attrs:", [a for a in dir(out) if not a.startswith("_")])
33  for name in ("speaker_diarization", "exclusive_speaker_diarization"):
34      ann = getattr(out, name, None)
35      if ann is None: print(f"{name}: MISSING"); continue
38      turns = [(round(s.start, 2), round(s.end, 2), str(l)) for s, _, l in ann.itertracks(yield_label=True)]
```

- Line 30: the **in-memory dict input** format, confirmed here before being used in `pipeline._audio_dict`.
- Lines 32–38: lists the output's attributes and prints the first turns of both annotations. This is where `exclusive_speaker_diarization` was confirmed to exist, which is why `use_exclusive: true` is possible at all.

```
46  inf = mm.embedding_inference()
47  from pyannote.core import Segment
49  file_dict = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
51  res = inf.crop(file_dict, Segment(0.5, 3.5))
52  print(f"crop result type: {type(res).__name__}, took {time.perf_counter()-t0:.2f}s")
53  vec = res[0] if isinstance(res, tuple) else res
55  print("embedding shape:", vec.shape, "dtype:", vec.dtype, "norm:", float(np.linalg.norm(vec)))
57  whole = inf(file_dict)
59  print(f"whole-file embedding shape: {np.asarray(wvec).shape}, took ...")
```

- Line 51: `crop` on a 3-second range — the exact call `embeddings._embed_segment` makes.
- Lines 53–55: confirmed the result is a plain array (not a tuple) with a **norm around 2.4**, which is why the module normalises.
- Lines 57–59: the whole-file call used by `embed_whole`.

```
63  from faster_whisper.vad import VadOptions, get_speech_timestamps
65  segs = get_speech_timestamps(audio, VadOptions(threshold=0.5), sampling_rate=sr)
66  print(f"silero vad: {len(segs)} segments, first={segs[0] if segs else None}")
67  print("PROBE OK")
```

The Silero VAD API, which is what `audio._silero_segments` wraps. `PROBE OK` at the end is the success marker.

**Not part of the module; no side effects** beyond the one-time model download.

---

<!-- walkthrough file: code_walkthrough\23_probe_diarization.md -->

# `scripts/probe_diarization.py` (34 lines)

**Purpose:** looks inside the diarization pipeline stage by stage on a clip where it was known to fail (the two-speaker clip reported as one speaker). Used to find out **where** the merge happens — segmentation, embeddings or clustering — instead of guessing.

**Imports:** `os`, `sys` (path), `torch`, and the module's `load_audio`, `Config`, `ModelManager`.

```
13  cfg = Config.load()
14  pipe = ModelManager.get(cfg).pipeline()
15  print("instantiated:", pipe.instantiated)
16  print("current params:", {k: str(v)[:60] for k, v in (pipe.parameters() if callable(pipe.parameters) else {}).items()})
```

- Line 15: `pipe.instantiated` tells whether the pipeline has been rebuilt with custom parameters — a detail that matters because `instantiate()` returns a **new** object in some pyannote versions rather than modifying in place.
- Line 16: prints the current parameter tree, truncated to 60 characters per value so nested dicts stay readable.

```
18  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
19  for fname in ("turns_test.wav", "convo_ami_nik.wav"):
20      audio, sr = load_audio(os.path.join(base, fname))
21      d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
23      seg = pipe.get_segmentations(d)
24      if isinstance(seg, dict):
25          for k, v in seg.items():
26              n = len(list(v.itertracks(yield_label=True))) if hasattr(v, "itertracks") else "?"
27              print(f"  segmentation[{k}]: {n} tracks")
30      emb = pipe.get_embeddings(d, seg)
31      print("  embeddings:", type(emb).__name__, getattr(emb, "shape", None))
32      out = pipe(d)
33      print("  final speakers:", sorted({l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}))
```

- Line 23: runs only the **segmentation** stage — this shows whether the problem starts there.
- Lines 24–28: the stage returns either a dict of annotations or one annotation, depending on the pipeline version, so both are handled.
- Line 30: runs the **embedding** stage on the segmentation.
- Line 32–33: the full pipeline, for comparison. If the segmentation already had one cluster, the problem is earlier than clustering; if it had several and the final output merged them, the clustering threshold is the suspect.

**Conclusion this script supported:** the segmentation produced multiple tracks and the merge happened at the clustering step, which is why `scripts/sweep_clustering.py` swept the clustering threshold next, and why the module ended up correcting the speaker count *after* the pipeline instead of trying to tune the threshold.

**Side effects:** none beyond loading the models.

---

<!-- walkthrough file: code_walkthrough\24_probe_turns.md -->

# `scripts/probe_turns.py` (47 lines)

**Purpose:** answers two questions at once: (1) *are the two voices separable at all* — measured on **ground-truth turn boundaries**, so diarization errors cannot blur the answer; and (2) *does forcing `num_speakers` help* the pipeline. The results are the evidence behind `diarization.min_speakers` and behind the post-hoc speaker-count correction in `pipeline.py`.

**Imports:** `json`, `os`, `sys` (path), `numpy`, `torch`, `pyannote.core.Segment`, and the module's `load_audio`, `Config`, `normalize`, `ModelManager`.

```
22  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
24  audio, sr = load_audio(os.path.join(base, "turns_test.wav"))
25  d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
26  gt = json.load(open(os.path.join(base, "ground_truth.json"), encoding="utf-8"))["turns_test.wav"]
```

Line 26: the clip's ground truth, so every measured embedding is from a **single real turn** — the cleanest possible probe of the embedding model.

```
28  vecs = []
29  for g in gt:
30      v = normalize(np.asarray(inf.crop(d, Segment(g["start"], g["end"]))))
31      vecs.append(v)
32      print(f"{g['speaker']:>5} {g['start']:5.2f}-{g['end']:5.2f} ({g['end']-g['start']:.1f}s)")
```

One embedding per true turn via `inf.crop`, normalised — the same operation `embeddings._embed_segment` performs.

```
34  print("\nper-turn cosine matrix")
35  print("      " + " ".join(f"{i:5d}" for i in range(len(vecs))))
36  for i, a in enumerate(vecs):
37      print(f"{i:2d} {gt[i]['speaker'][:3]:>3} " + " ".join(f"{float(np.dot(a, b)):5.2f}" for b in vecs))
```

The full 6×6 matrix with the true speaker name in the row label. With unit vectors the dot product **is** the cosine — that is why `db.normalize` matters.

```
39  same = [... np.dot(vecs[i], vecs[j]) ... if gt[i]["speaker"] == gt[j]["speaker"]]
40  diff = [... if gt[i]["speaker"] != gt[j]["speaker"]]
41  print(f"\nsame-speaker turns: mean={np.mean(same):.3f} max={np.max(same):.3f}")
42  print(f"different-speaker turns: mean={np.mean(diff):.3f} max={np.max(diff):.3f}")
```

The pair of numbers that define the achievable separation. **Measured:** same-speaker mean ≈ 0.78, different-speaker mean ≈ 0.10, max different ≈ 0.27 — a wide, clean gap. This is why `matching.identified_threshold` 0.42 was chosen: it sits in the middle of the gap with margin on both sides.

```
44  for kwargs in ({}, {"num_speakers": 2}, {"min_speakers": 2, "max_speakers": 3}):
45      out = pipe(d, **kwargs)
46      turns = [(round(s.start, 1), round(s.end, 1), l) for s, _, l in out.speaker_diarization.itertracks(yield_label=True)]
47      print(f"\npipeline{kwargs or ' (auto)'}: {len({t[2] for t in turns})} speakers, {len(turns)} turns -> {turns[:8]}")
```

Three runs: automatic, forced exactly two, and a 2–3 range. Line 47 prints the speaker count and the first eight turns for each.

**Result that shaped the design:** on the clean two-voice clip the automatic run produced **1 speaker**, `num_speakers=2` produced 2, and `min_speakers=2, max_speakers=3` also produced 2. That proved the VBx clustering threshold was merging distinct voices on this kind of audio — so the module sets `min_speakers: 2` by default and re-splits merged clusters afterwards using the enrolled voiceprints (`_split_clusters_by_enrollment`).

**Side effects:** none (read-only). **Fragile:** line 22 hard-codes this laptop's path.

---

<!-- walkthrough file: code_walkthrough\25_diag_embeddings.md -->

# `scripts/diag_embeddings.py` (75 lines)

**Purpose:** the script that diagnosed the real bug behind "everything is ami". It compares an **enrolment clip** with each **diarized speaker** of a test file and prints a full similarity matrix, plus a per-segment breakdown. This is where the difference between "embedding the whole clip" and "embedding per segment" was found.

**Imports:** `os`, `sys` (path), `numpy`, `torch`, `pyannote.core.Segment`, and the module's `detect_speech`, `load_audio`, `total_speech_s` (imported but unused), `Config`, `normalize`, `ModelManager`.

## `emb_file(path)` (lines 23–29)

```
23  def emb_file(path):
24      audio, sr = load_audio(path)
25      segs = detect_speech(audio, sr, cfg.data["vad"])
26      pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segs]
27      clean = np.concatenate(pieces)
28      d = {"waveform": torch.from_numpy(clean).unsqueeze(0), "sample_rate": sr}
29      return normalize(np.asarray(inf(d)))
```

- Lines 25–27: the speech segments are cut out and **joined into one array with the silences removed**, then embedded as a single "whole" call. This is exactly what `enroll` does (`embeddings.embed_whole` after `detect_speech`).
- This is the **enrolment side** of the comparison, so the enrolment method itself is validated here too.

## `emb_segments(path, segments)` (lines 32–40)

```
32  def emb_segments(path, segments):
33      audio, sr = load_audio(path)
34      d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
35      vecs, ws = [], []
36      for s, e in segments:
37          v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
38          vecs.append(v)
39          ws.append(e - s)
40      return normalize(np.average(np.stack(vecs), axis=0, weights=ws))
```

The **processing side**: one embedding per diarized segment, then a **duration-weighted average**, normalised again. This mirrors `embeddings.average_embeddings`.

## The comparison (lines 43–63)

```
43  enroll = {
44      "ami": emb_file(os.path.join(base, "enroll_ami.wav")),
45      "nik": emb_file(os.path.join(base, "enroll_nik.wav")),
46      "stranger": emb_file(os.path.join(base, "stranger.wav")),
47  }
49  convo = os.path.join(base, "convo_ami_nik.wav")
51  spk = {
52      "SPK00": [(1.23, 4.79), (9.63, 13.08), (15.22, 16.5), (17.4, 22.9)],
53      "SPK01": [(5.45, 9.38), (13.68, 14.48), (23.5, 28.3)],
54  }
55  infile = {k: emb_segments(convo, v) for k, v in spk.items()}
```

- Lines 51–54: the diarization turns **pasted in by hand** from the probe output. That is a deliberate simplification (the probe script is not run as a library) and a hard-coded dependency on that particular file — this script cannot be re-run meaningfully after the audio changes.
- Line 55: one embedding per diarized speaker, so the matrix compares enrolment vectors against speaker vectors.

```
57  names = list(enroll) + list(infile)
59  print("\nCosine similarity matrix")
60  print("           " + "".join(f"{n:>10}" for n in names))
61  for a in names:
62      row = "".join(f"{float(np.dot(vecs[a], vecs[b])):10.3f}" for b in names)
63      print(f"{a:<10} {row}")
```

A five-by-five matrix of unit-vector dot products: three enrolment clips and two diarized speakers.

## Per-segment breakdown (lines 65–74)

```
66  audio, sr = load_audio(convo)
67  d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
68  for label, segs in spk.items():
69      for s, e in segs:
70          v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
71          print(f"  {label} {s:6.2f}-{e:6.2f}: ami={...} nik={...} str={...}")
```

Every individual segment against all three enrolment voices. This is the part that exposed the bug: segments labelled `SPK00` were sometimes clearly closer to nik (0.7+) than to ami — proving the **diarization label was wrong for those segments**, not the embeddings.

**Findings that shaped the module:**

1. On this audio, the diarization merged the two voices into one cluster, and its label boundaries drifted across the real turns. The fix was the enrollment-guided re-split in `pipeline._split_clusters_by_enrollment`, plus a default `min_speakers: 2`.
2. A **merged** speaker vector (weighted average over several segments) blurs towards the dominant voice; embedding **per segment** and averaging the *scores* is more robust. That is why `matcher.score_speaker` averages per-segment scores, not just the vectors.

**Fragile:** hard-coded paths and hard-coded `spk` turn lists; **read-only** otherwise.

---

<!-- walkthrough file: code_walkthrough\26_sweep_clustering.md -->

# `scripts/sweep_clustering.py` (27 lines)

**Purpose:** a tiny parameter sweep: run diarization on three clips at five clustering thresholds and print how many speakers each combination finds. Used to check whether tuning the threshold could have solved the merge, before deciding to fix it in code.

**Imports:** `os`, `sys` (path), `torch`, and the module's `load_audio`, `Config`, `ModelManager`.

```
13  cfg = Config.load()
14  pipe = ModelManager.get(cfg).pipeline()
15  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
16  clips = {"turns": "turns_test.wav", "convo": "convo_ami_nik.wav", "stranger": "stranger_test.wav"}
17  thresholds = [0.6, 0.7, 0.8, 0.9, 1.0]
```

Three clips — clean two-speaker turns, a natural conversation and the stranger clip — times five thresholds (VBx clustering threshold; higher means fewer, larger clusters).

```
19  for t in thresholds:
20      pipe.instantiate({"clustering": {"threshold": t}})
21      row = []
22      for name, fname in clips.items():
23          audio, sr = load_audio(os.path.join(base, fname))
24          out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
25          labels = {l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}
26          row.append(f"{name}={len(labels)}")
27      print(f"threshold {t}: " + "  ".join(row), flush=True)
```

- Line 20: `pipe.instantiate({...})` **rebuilds** the pipeline with the new parameter. Note that the return value is discarded — in pyannote 4.x `instantiate` mutates the pipeline in place, so this works, but the code would silently use the old pipeline if that ever changed. That reliance is exactly why `models.py` captures the return value defensively.
- Lines 24–25: count the distinct speaker labels per clip.
- Line 27: `flush=True` so each line appears immediately even when redirected.

**Output (real):** for every threshold from 0.6 to 1.0 the result was the same — `turns=1 convo=2 stranger=2` (turns_test is the clip that merges). That was the evidence that **no threshold value fixes the clean two-voice clip**: the problem is in the clustering's decision on that audio, not in a threshold that could be tuned. Hence the post-processing approach in `pipeline.py` instead of a magic number in `config.yaml`.

**Cost:** 15 full diarization runs; about four minutes on this CPU. **Read-only.**

---

<!-- walkthrough file: code_walkthrough\27_show_output.md -->

# `scripts/show_output.py` (14 lines)

**Purpose:** a one-screen view of a transcript JSON file. Not a test, not part of the module — a convenience for inspecting output during development and for producing the tables in MODULE_DOCS section 11.

**Usage:** `python scripts\show_output.py tests\outputs_local\convo.json` — it accepts several files at once.

```
5  for path in sys.argv[1:]:
6      data = json.load(open(path, encoding="utf-8"))
7      print(f"== {path}")
```

Lines 5–7: loops over every argument; `open()` without a context manager (the file is closed at exit; harmless here but a lint smell).

```
8      for s in data["speakers"]:
9          print(f"   speaker {s['speaker_key']}: {s['display_label']} [{s['status']}] "
10               f"score={s['match_score']} speech={s['total_speech_s']}s")
```

Lines 8–10: prints each speaker **exactly as the contract defines it** — `speaker_key` (the diarization label), `display_label` (the human label), `status` (`identified`/`uncertain`/`unknown`), `match_score`, and `total_speech_s`. This is the quickest way to check the contract fields exist and have sensible values after any change.

```
11     for u in data["utterances"]:
12         flag = " OVERLAP" if u["overlap"] else ""
13         print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['speaker_key']:>10} "
14               f"{u['display_label']:<24}{flag} | {u['text'][:70]}")
```

Lines 11–14: one line per utterance — start, end (two decimals), the diarization key, the label, an `OVERLAP` marker, and the first 70 characters of the text. Line 13 formats `speaker_key` right-aligned in 10 characters and line 14 the label left-aligned in 24, so columns line up.

**Robustness:** it assumes every key exists. A transcript from an older version, or a file truncated by a kill, raises `KeyError`/`JSONDecodeError` — it has no error handling on purpose, so a broken file is obvious rather than silently displayed.

**Known behaviour:** when a person was renamed *after* processing, the file still shows the old label — correct, because the saved JSON is a snapshot; the live label comes from the database (`list-people` / `show`), as described in MODULE_DOCS issue I-5.

---

<!-- walkthrough file: code_walkthrough\28_show_eval.md -->

# `scripts/show_eval.py` (13 lines)

**Purpose:** prints the per-sentence rows of an evaluation report in a readable table — the source of the row-by-row tables in MODULE_DOCS section 11.4. It reads `report.json`, produced by `tests/run_eval.py`; it computes nothing itself.

```
6  report = json.load(open(Path(__file__).parent.parent / "tests" / "outputs" / "eval" / "report.json", encoding="utf-8"))
7  files = sys.argv[1:] or list(report["files"])
```

- Line 6: the report path is **fixed**, relative to the script (`parent.parent` = the project root), so it must be run from anywhere but always reads the same file.
- Line 7: with no arguments, every file in the report; with arguments, only the named clips.

```
8  for name in files:
9      f = report["files"][name]
10     print(f"== {name}  accuracy={f['accuracy']} stranger={f['stranger_utterances']} wrongly_named={f['stranger_wrongly_named']}")
```

Line 10 prints the three headline numbers per clip: accuracy (correct out of compared), how many sentences the stranger actually spoke, and how many of those the module **wrongly named** — the honesty metric the user asked for.

```
11     for r in f["rows"]:
12         mark = "OK " if r["ok"] else "BAD"
13         print(f"   {mark} {r['start']:6.2f}-{r['end']:6.2f} exp={r['expected']:<9} pred={r['predicted']:<22} "
14               f"status={r['status']:<10} score={r['score']} | {r['text'][:50]}")
```

- Line 12: `OK`/`BAD` from the evaluator's own verdict — the script never re-judges.
- Line 13: expected vs predicted label, status, score, and the first 50 characters of the transcript. Rows where `expected` is `None` (overlap or silence) appear with `exp=None` and do not count towards the accuracy, which is visible in the output and is why the accuracy denominators in the report differ between clips.

**Failure mode:** if `run_eval.py` has not been run, line 6 raises `FileNotFoundError` — there is no friendly message. Not part of the module.

---

<!-- walkthrough file: code_walkthrough\29_quick_process.md -->

# `scripts/quick_process.py` (21 lines)

**Purpose:** the shortest way to run a real file through the module with the **evaluation database** and print the result — one line of setup, one call. Used during development to see the effect of a change in under a minute (well, under a minute plus two to four minutes of CPU work).

```
6  ROOT = Path(__file__).resolve().parent.parent
7  sys.path.insert(0, str(ROOT))
9  from voice_labeler.pipeline import VoiceLabeler  # noqa: E402
```

Lines 6–9: same `sys.path` trick as the probes, so it runs as a plain script.

```
11  lab = VoiceLabeler(ROOT / "tests" / "eval_config.yaml")
12  for arg in sys.argv[1:]:
13      path = Path(arg) if Path(arg).is_absolute() else ROOT / "tests" / "audio" / arg
14      result = lab.process_audio(path, output_path=ROOT / "tests" / "outputs" / "eval" / f"{path.stem}.json")
```

- Line 11: constructs the labeler with `tests/eval_config.yaml` — the config whose database already contains the enrolled voices. Creating the labeler **loads all models**; every file in the loop then reuses them (the "load once, reuse" requirement).
- Line 13: a bare name is looked up in `tests/audio/`, an absolute path is used as given.
- Line 14: the transcript is written to `tests\outputs\eval\<name>.json`. **Warning:** running this on the same name as a file that `run_eval.py` produced **overwrites the evaluation output**. During the work this was avoided by using the `doc_demo` folder for the documentation demo.

```
15      print(f"== {path.name}")
16      for s in result["speakers"]:
17          print(f"   {s['speaker_key']}: {s['display_label']} [{s['status']}] {s['match_score']} speech={s['total_speech_s']}s")
18      for u in result["utterances"]:
19          flag = " OVERLAP" if u["overlap"] else ""
20          print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['display_label']:<24}{flag} | {u['text'][:60]}")
21      print("   timings:", json.dumps(result["timings"]))
```

- Lines 16–17: the speakers block, one line per speaker.
- Lines 18–20: the sentences, with the overlap marker.
- Line 21: the `timings` dict printed as JSON — the quickest way to see whether a change made processing slower.

**Note:** it uses the **returned dict**, not the JSON file, so what it prints is exactly the contract object; the file is a side effect.

**Dev-only:** not imported by the module or by the tests; depends on `tests/eval_config.yaml` and on that database being enrolled.
