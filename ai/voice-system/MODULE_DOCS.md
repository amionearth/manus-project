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
