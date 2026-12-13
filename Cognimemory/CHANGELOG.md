# CHANGELOG

## AI Setup, Self-test and design refresh — 2026-12-13

### Added
- **AI Setup & Optimization wizard** (`comem/models/setup.py`,
  `desktop_app/ui/pages/ai_setup.py`): real hardware detection, capability
  profiles, memory budget with OS/app reserves, three explainable plans,
  approved model downloads, a real grounded-answer benchmark, and a
  configuration saved to `%LOCALAPPDATA%\Cognimemory\ai_config.json`.
- **Self-test page** with read-only checks and an optional real brain inference.
- **Verification scaffold** (`verification/`): `verify_all.py`, report, open issues.
- Theme refreshed to the warm ivory/navy/teal palette with larger type,
  visible focus and 48-64 px primary actions.

### Fixed
- Liquid embedding **and PII** remote code no longer leak global LFM2 patches:
  both are isolated to their own calls, restoring the brain and vision models
  in the same process (this had produced empty benchmark answers after PII).

### Measured
- 59 tests pass. Final benchmark: English QA 5/5, abstention 2/2, retrieval
  2/2, caption 1/1, PII 4/4, preemption 1/1 (30.4 s); JSON extraction 1/3;
  Malayalam 0/1.

## Liquid AI model stack — 2026-12-13

### Added
- **Model Manager** (`comem/models/`): live Hub availability/licence checks, download with
  byte progress and explicit approval, install metadata, hardware profiles (CPU/RAM/disk/GPU),
  transformers and llama.cpp backends, load/unload, LRU eviction, memory-pressure handling,
  warm-up, per-model RAM/VRAM/timing metrics, health checks.
- **Priority scheduling**: the 10-level product priority list; an interactive patient request
  pauses background workers and cancels a running background generation at the next token.
- **Semantic index** (`memory_embeddings` table) using LFM2.5-Embedding-350M; optional Liquid
  brain rewriting of evidence-grounded answers (`COGNIMEMORY_USE_LIQUID_BRAIN=1`).
- **Model Manager page** in the desktop app with real status and downloads.
- **Scripts**: `model_audit.py`, `model_download.py`, `model_benchmark.py`; real benchmark
  reports in `reports/model_benchmark.{json,md}`.
- **Docs**: `MODEL_STACK.md`.

### Notes
- Required Liquid models are not bundled in the installer (per specification); they are
  downloaded per user into `%LOCALAPPDATA%\Cognimemory\models`.
- Runtime is transformers (CPU bf16); llama.cpp/GGUF is supported but has no Windows wheel
  for Python 3.12 on this machine.

## 1.0.0 — 2026-12-13

Native Windows desktop application (Cognimemory).

### Added
- **Qt 6 desktop app** (`desktop_app/`): PySide6 Widgets, 11 pages, calm theme, sidebar and
  top bar with engine/phone status, close-to-tray, patient mode with very large controls and
  caregiver password to return.
- **Tray and notifications**: exact menu from the product spec, status tooltips without
  private text, native tray notifications for reminders/family/system, privacy mode, history.
- **First-run wizard**: profile/timezone/language, CPU/RAM/disk detection, module checks,
  database creation, health checks.
- **Single instance** (QLocalServer), **startup at login** (HKCU Run, off by default,
  reversible), embedded engine (no heavy work on the GUI thread), `Cognimemory.Worker.exe`
  headless mode.
- **Packaging**: `Cognimemory.spec` (PyInstaller onedir), `scripts/build_windows.ps1`,
  `scripts/package_windows.ps1`, Inno Setup `installer/setup.iss`, third-party licenses,
  icon, version metadata. Installer is `dist/Cognimemory-Setup.exe` (~486 MB).
- **Data layout**: program in `C:\Program Files\Cognimemory`, config/logs/DB in
  `%LOCALAPPDATA%\Cognimemory`, media in `Documents\Cognimemory`; uninstall preserves data.
- **Docs**: `DESKTOP_TEST_REPORT.md`, `documentation/DESKTOP_ARCHITECTURE.md`,
  `documentation/INSTALL_AND_TROUBLESHOOTING.md`.

### Fixed
- Second launch crashed with `AttributeError: 'CognimemoryApp' object has no attribute
  'controller'`; `run()` now exits cleanly when the single-instance guard returns early.
- `reminders.due_now` compared ISO strings, so microsecond due times never fired; now parses
  datetimes.
- Build script aborted on PyInstaller's stderr output under `$ErrorActionPreference=Stop`.
- UI defects found in screenshots: squeezed card titles, unscoped stylesheets, top-bar
  overflow, wrong photo modality value, overlapping people cards, ask-chip overflow.

## 0.1.0 — 2026-12-13

First integrated build.

### Added

- **Capture layer**: durable save before AI, SHA-256 de-duplication, ISO-offset validation,
  media-root containment, extension allowlist, parsed-instant event grouping (10 min),
  text sources for notes and family messages.
- **Canonical person registry**: candidates vs confirmed people, voice/face links with
  confidence and confirmer, rename, merge, duplicate detection; confirming a named person's
  link promotes the person to `confirmed`.
- **Scheduler**: durable SQLite job queue with P0–P7 priorities, leases, heartbeat,
  checkpoints, retries, pause/resume, idempotency keys and a live-request gate.
- **Workers**: voice processing (real diarization + STT + speaker matching → utterances,
  event people, commitments, extractive summary, memory ingestion), face processing
  (YuNet/SFace → sightings), memory background consolidation.
- **Memory ingestion**: transcripts are passed to `memory_core` with canonical person IDs.
- **Live assistant**: rule intents (reminder, who visited, where is, summary, memory,
  camera), citations, abstention, repeat-question detection, contract validation.
- **Fast live STT**: faster-whisper `small` int8 for short spoken questions.
- **Reminders**: commitment extraction, deterministic due parsing (tomorrow/tonight/in N
  days/weekday + time), UTC+local storage, medical guardrail, duplicate suppression,
  delivery log, acknowledge/snooze, missed marking, Windows toast with in-app fallback.
- **Family**: PBKDF2 auth, four roles and permissions, hashed session tokens, family threads
  whose messages are also evidence, expiring share links with use limits.
- **HTTP API**: 40+ routes for auth, capture (device key), dashboard, events, people,
  tasks, ask/ask-voice, notes, sources, media, shares, messages, users, jobs,
  notifications, models, audit.
- **UI**: caregiver shell (overview, live assistant, timeline with evidence, people,
  photos, audio, tasks, family, devices, privacy), patient screen, family portal, login.
  Auth cookie so `<audio>`/`<img>` evidence plays.
- **Desktop**: pywebview window with browser fallback; `scripts/start.ps1` / `stop.ps1`.
- **CLI**: init, serve, desktop, capture, process, ask, tasks, tick, backup, health,
  enroll-voice, enroll-face.
- **Tests**: 42 tests, including real-model integration and a full-stack HTTP demo.
- **Docs**: README, PROJECT_AUDIT, INTEGRATION_MAP, MODEL_INVENTORY,
  MODEL_BENCHMARK_REPORT, TEST_REPORT, DATA_SCHEMA, PRIVACY_AND_SECURITY, RISK_REGISTER,
  KNOWN_LIMITATIONS, this changelog, migrations guide, demo script.

### Fixed during testing

- Voice job crashed on a missing `_summarize_event`.
- Confirmed links left people as candidates (assistant abstained).
- Dashboard counted only `family` messages and used a UTC date against local timestamps.
- Media playback failed without a cookie.
- "Remember This" sent the wrong JSON field.
- Event grouping used string comparison across timezone offsets.
- Demo script read wrong response keys (`answer`, `due_at`, jobs envelope).
- `health()` crashed on the string `device_key` entry.
- `/api/ask/voice` failed with PyAV 19 (`metadata_errors` removed) — audio is now decoded
  directly in `live_stt.decode_audio`.
- A long conversation uploaded as a "question" produced a nonsense answer — such speech is
  now rejected with a clarification prompt.

### Not in this version

Phone app, live camera client, VLM photo understanding, YAMNet, server-side TTS, native Qt
shell, encryption at rest, retention job, password-change UI, Malayalam verification.
See `KNOWN_LIMITATIONS.md`.
