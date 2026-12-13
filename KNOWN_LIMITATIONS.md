# KNOWN_LIMITATIONS

Everything below is a real gap in this build, not a roadmap promise.

## Not implemented

| Area | Status | Notes |
| --- | --- | --- |
| Phone application / live WebRTC capture | **NOT IMPLEMENTED** | The phone is a capture peripheral via `POST /api/capture`. `phone-test-lab` is not integrated. |
| Live camera preview / "who is this?" from a live image | **NOT IMPLEMENTED** | The assistant answers "take a photo with the camera button", but no camera client ships. |
| Photo understanding (VLM scene description) | **NOT IMPLEMENTED** | Only face detection/recognition on photos. |
| Sound-event tagging (YAMNet) | **NOT IMPLEMENTED** | |
| Server-side TTS (Kokoro/Kitten) | **NOT IMPLEMENTED in COMEM** | The patient screen uses the browser's `speechSynthesis`. |
| Native PySide6/Qt shell | **NOT IMPLEMENTED** | A `pywebview` wrapper (`python -m comem desktop`) is provided instead; it was not launched during this build (NOT RUN). |
| Encryption at rest | **NOT IMPLEMENTED** | SQLite and media are unencrypted. |
| Retention enforcement job | **NOT IMPLEMENTED** | `privacy.retention_days` is read but not scheduled. |
| Password change UI | **NOT IMPLEMENTED** | Create a new admin via API and disable the old account. |
| Delete-capture UI | **NOT IMPLEMENTED** | `CaptureGateway.delete_source()` exists and is audited; no button. |
| Rate limiting / CSP / TLS | **NOT IMPLEMENTED** | Acceptable only because the server binds to loopback. |
| Scheduled/nightly consolidation through memory_core LLMs | **PARTIAL** | `memory.background` runs `MemoryCore.run_background(2 s)`; the LFM endpoints are not running, so no LLM consolidation happens. |

## Unverified

| Area | Why |
| --- | --- |
| Malayalam speech (STT or TTS) | Never tested on Malayalam audio. faster-whisper `small` may transcribe some Malayalam, but this is **unverified** and not claimed. |
| Live voice question on webm/opus uploads from the browser | Verified with a WAV; the PyAV fallback for compressed browser formats was not exercised. |
| Face identification of a *known* person | The face gallery had no enrollments; only "unknown" was observed. |
| Windows toast delivery | `winotify` may not be installed; the code falls back to the in-app feed and logs the reason. |
| Audible browser TTS | Called in the UI; audio output not confirmed in the automated check. |
| Multi-day scale | Only a handful of events; performance at thousands of events is unknown (dashboard scans the last 60 events, grouping scans the last 100). |

## Behaviour worth knowing

- Archival voice processing takes 66–86 s for 30 s of audio on this CPU (≈2.3–3× real time).
  A visit is available in the timeline only after that finishes; the job list shows progress.
- The voice module is configured with the **evaluation** database
  (`voice-system\tests\eval_config.yaml`, people `ami`/`nik`). Real use requires changing
  `modules.voice_labeler.config` and enrolling real voiceprints.
- `memory_core` answers without LFM models are template answers over retrieved evidence;
  they are honest but not conversational.
- Event grouping is a fixed 10-minute window; it does not understand "the same visit".
- The assistant is rule-based (intent regexes + memory_core). It does not call a chat model.
- A caregiver acknowledging a reminder does **not** prove the action happened; the audit log
  records it as an acknowledgement only.
