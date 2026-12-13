# DATA_SCHEMA

SQLite database at `data/comem.db` (WAL mode, foreign keys on). Schema version is tracked in
`schema_migrations` (currently **version 1**). The canonical DDL lives in
`comem/db.py::SCHEMA`; migrations are applied idempotently on startup.

## Conventions

- IDs are time-sortable strings with a type prefix: `per_`, `evt_`, `src_`, `cap_`, `utn_`,
  `tsk_`, `msg_`, `shr_`, `job_`, `lnk_`, `aud_`, `fac_`.
- Timestamps are ISO-8601 strings **with an explicit offset**. UTC is used for system events;
  capture timestamps keep the device's local offset.
- Due dates keep both forms: `due_at_utc` (sortable, used by the scheduler) and
  `due_at_local` (shown to the user).
- JSON columns are TEXT with a `*_json` suffix.
- Evidence is immutable: captures, utterances and sightings are never overwritten by AI
  output; corrections are separate rows (renames, merges) plus an audit entry.

## Tables (28, counted from the live database)

### Evidence

| Table | Key columns | Purpose |
| --- | --- | --- |
| `captures` | source_id, capture_id, device_id, modality(`audio`/`photo`/`text`), captured_at, received_at, timezone, media_path, sha256, consent_context, metadata_json, duplicate_of | Every stored input; `sha256` enforces de-duplication |
| `events` | event_id, occurred_at, title, summary, status, memory_event_id | A visit/session grouping sources |
| `event_sources` | event_id, source_id, role | Many sources per event (conversation + photo) |
| `utterances` | utterance_id, event_id, source_id, person_id, display_label, speaker_status, text, start_s, end_s, confidence | One row per diarized turn |
| `face_sightings` | sighting_id, source_id, event_id, person_id, external_id, status, confidence, bbox_json | One row per detected face |
| `events_fts` | event_id, title, summary (FTS5) | Full-text search over events |

### Identity

| Table | Key columns | Purpose |
| --- | --- | --- |
| `people` | person_id, name, relation, status(`confirmed`/`candidate`/`unknown`/`blocked`), consent, consent_source, notes | Canonical persons |
| `person_aliases` | person_id, alias | Alternative names |
| `identity_links` | link_id, person_id, module(`voice`/`face`), external_id, external_label, confidence, status, confirmed_by, confirmed_at | Maps module IDs to canonical persons |
| `event_people` | event_id, person_id, status, confidence, source_id | Who was present |

### Reminders

| Table | Key columns | Purpose |
| --- | --- | --- |
| `tasks` | task_id, title, action, due_at_utc, due_at_local, timezone, recurrence, priority, status(`pending`/`needs_scheduling`/`delivered`/`completed`/`dismissed`/`snoozed`/`missed`), created_by, source_event_id, source_utterance_id, source_text, confidence, medical, notes, acked_at, ack_kind, snoozed_until | Reminders and commitments |
| `task_deliveries` | delivery_id, task_id, due_at, delivered_at, channel, status, detail | Delivery log |

### Family, auth and privacy

| Table | Key columns | Purpose |
| --- | --- | --- |
| `family_users` | user_id, username, display_name, password_hash, salt, role, person_id, disabled | PBKDF2-hashed accounts; roles admin/caregiver/family/patient |
| `auth_sessions` | token_hash, user_id, expires_at, revoked_at | Hashed bearer tokens |
| `family_sessions` | session_id, title | Family conversation threads |
| `messages` | message_id, session_id, sender_user_id, role, text, source_id | Family thread; each message is also a text source |
| `shares` | share_id, token_hash, target_type, target_id, created_by, expires_at, max_uses, uses, revoked_at | Expiring evidence links |
| `questions` | question_id, user_id, text, normalized, asked_at | Asked questions (repeat detection) |
| `audit` | audit_id, at, user_id, action, object_type, object_id, detail_json | Append-only action trail |

### Operations

| Table | Key columns | Purpose |
| --- | --- | --- |
| `jobs` | job_id, job_type, priority, payload_json, status, attempts, max_attempts, checkpoint_json, lease_until, worker, idempotency_key, error | Durable queue |
| `settings` | key, value | Device key, etc. |
| `meta` | key, value | Free-form metadata |
| `schema_migrations` | version, applied_at | Migration ledger |

## Versioned JSON contracts

Stored in `comem/schemas/`, validated with jsonschema Draft 2020-12 by `comem/contracts.py`:

| Contract | Used for | Extra-property policy |
| --- | --- | --- |
| `capture.created/v1` | response envelope of every capture | forbids unknown fields; `event_id`/`duplicate_of` are response-only |
| `memory.answer.completed/v1` | every assistant answer | requires schema_version, answer_id, question, abstained, spoken_answer, caregiver_answer, claims, citations, created_at |
| `reminder.created/v1` | reminder creation | requires task identity, status and source |

The API echoes `"contract": "memory.answer.completed/v1"` on `/api/ask` responses.

## Backups and migrations

- `python -m comem backup` writes a consistent copy via SQLite's backup API to
  `data/backups/comem_<UTC>.db`. **Media files are not included** — copy `data/media/`
  alongside the database.
- Migrations are numbered; add a new `INSERT`/`ALTER` block guarded by
  `SELECT MAX(version)` and bump the number. See `migrations/README.md`.
