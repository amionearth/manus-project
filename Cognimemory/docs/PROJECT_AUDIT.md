# PROJECT_AUDIT — state of the four modules before COMEM

Date: 2026-12-13. Audit was performed by reading each module's source and configuration
and by running its public entry points before writing any COMEM code. No module source was
modified.

## 1. `voice-system` (VoiceLabeler)

**What exists.** A full offline pipeline: VAD (pyannote segmentation) → diarization
(`pyannote/speaker-diarization-community-1`) → per-turn STT (faster-whisper `small`, int8,
CPU) → speaker embedding (`pyannote/wespeaker-voxceleb-resnet34-LM`) → matching against an
enrolled voiceprint database. Public API: `VoiceLabeler.process_audio(path, captured_at=...,
output_path=...)` returning speakers, utterances (speaker key, text, start, end,
confidence), and a JSON transcript path.

**State at audit time.**

- Real HF models downloaded and cached; `HF_TOKEN` was already configured by the user.
- A test audio file `tests/audio/convo_ami_nik.wav` (28.76 s, two speakers) and an
  evaluation database `tests/eval_config.yaml` containing `p_ami` and `p_nik` existed.
- Measured: 13 diarization turns, 2 speakers, 85 words, 16 utterances, 66–86 s per run
  (RTF 2.3–3.0 on CPU). Speaker matching: ami 0.576, nik 0.597 (threshold 0.42).
- The module has its own SQLite database and logging; it is a library, not a service.

**Implications for COMEM.** (a) CPU-only diarization is slow: ~1 minute per 30 s of audio,
so it must never block a live question. (b) A separate fast STT path is required for live
questions (COMEM uses faster-whisper `small` directly). (c) The evaluation database names
people `ami`/`nik`; production use requires real enrollments. (d) Module IDs (`p_ami`) must
be mapped to COMEM's canonical `person_id`; never treat a name string as identity.

## 2. `face_identifier`

**What exists.** YuNet detection + SFace recognition (ONNX, CPU, ~37 MB of models), quality
gates (size, blur, brightness, pose), a gallery with cosine threshold 0.55 and an
"uncertain band" of 0.05, and an "unknown sightings" mechanism. API:
`FaceIdentifier(config).identify(path)` and `.enroll_image(path, name, relation)`.

**State at audit time.**

- Models present; sample capture `captures/capture_20261212_224003_620878.jpg` exists.
- **The gallery had no enrolled people**, so `identify()` detected one face
  (bbox ~294,179,125×166) and returned status `unknown` with confidence 0.0.
  This is correct behaviour (no invented identity) but means face identification needs an
  explicit enrollment step before it can name anyone.
- The module does not encrypt its SQLite database (documented in its own config).

## 3. `memory_core_windows_x64\memory_core`

**What exists.** Structured memory: `ingest_voice`, `ingest_text`, `ingest_face`,
`ingest_photo`, `query(question)` → `{detail: {answer, claims, abstained,
retrieved_event_ids}, spoken}`, `run_background(budget_seconds)`, `delete_person`.
Retrieval is hybrid (person/action/object/place/time/speaker/lexical/semantic/topic/
provenance weights) with hard constraints on speaker/time and an abstain threshold of 2.0.

**State at audit time.**

- The design expects local LFM models through `llama_cpp`/local HTTP servers on
  `127.0.0.1:8080` (chat) and `:8081` (embeddings). **Neither endpoint was running**, and
  the LFM GGUF files were not verified to be present. In this state `memory_core` falls back
  to hash embeddings and template answers — it still retrieves and answers, but without LLM
  paraphrase.
- `ingest_text` and `query` were exercised directly; both worked.
- Its config sets `profile_person_id: ami` and a 20-minute event window; COMEM uses its own
  10-minute capture window and passes person IDs explicitly.

**Implication.** COMEM's own answers ("What did we talk about?") are a deterministic
template when the LFM endpoints are absent. This must be reported as such, not as an LLM
answer. Starting the LFM servers is a configuration step, not a code change.

## 4. `phone-test-lab`

**What exists.** A FastAPI + WebRTC iOS test lab for streaming video/audio from a phone to
this PC, with its own signalling and UI.

**State at audit time.** Functional as a lab, but coupled to iOS/WebRTC client code and not
designed as a stable capture API. It was **not integrated** in v1. COMEM instead exposes a
small, authenticated `POST /api/capture` endpoint (device key or caregiver session) that any
client can call. The lab remains available for experiments.

## Gaps the build had to close

1. **No durable capture layer.** Modules accept file paths; nothing guarantees the bytes are
   stored before AI runs, de-duplicated, or grouped into visit events.
2. **No canonical identity.** Voice IDs and face IDs were independent; nothing linked them,
   nothing prevented a candidate from being treated as confirmed.
3. **No scheduler.** Heavy CPU inference had no queue, priorities, leases, retries or
   pre-emption for live questions.
4. **No product surface.** No authentication, roles, reminders, family sharing, audit trail
   or UI.
5. **No tests around the seams** (timezones, offsets, duplicate uploads, medical reminders).

## Risks identified during the audit and how COMEM addresses them

| Risk | Mitigation in COMEM |
| --- | --- |
| A wrong speaker match is silently trusted | Links start as `candidate`; a named person is only `confirmed` by a caregiver action; assistant only names `identified`/`confirmed` people |
| Hallucinated answers | Assistant is rule-based over stored rows and `memory_core` output; it abstains when no evidence exists; every answer carries citations and a contract check |
| Medical automation | Reminders extracted from speech alone that mention medication are created as `needs_scheduling`, never delivered automatically |
| Data loss on crash | Capture writes to disk + SQLite transaction before enqueueing; WAL mode; jobs have checkpoints and retries |
| Timezone mistakes | All timestamps are stored with offsets; due dates keep both UTC and local forms; event grouping compares parsed instants |
| Eval data mistaken for production | `config.yaml` points voice at the evaluation DB; README and limitations state this explicitly |
