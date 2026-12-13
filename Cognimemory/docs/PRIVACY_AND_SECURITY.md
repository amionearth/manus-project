# PRIVACY_AND_SECURITY

## Principles

1. **Local-first.** The server binds to `127.0.0.1`. Audio, photos, transcripts, names,
   embeddings and reminders stay in `COMEM\data\`. The only network activity is model
   download by the underlying modules (Hugging Face) when a model is not cached, and
   optional family access that *you* explicitly configure.
2. **Consent before identity.** A new voice or face is never named automatically. It appears
   as a `candidate`/`unknown` person until a caregiver confirms a name. Synthetic fixtures
   are used in tests; no third-party person was enrolled in this build.
3. **Evidence is immutable.** AI output is stored next to the original media, never over it.
   Deletion is an explicit, audited action.
4. **Least privilege.** Every personal-data route requires a session and a role permission.

## Authentication and roles

- Passwords: PBKDF2-HMAC-SHA256 with per-user salt (120,000 iterations).
- Sessions: 32-byte URL-safe tokens, stored only as SHA-256 hashes, 12-hour default expiry,
  revocable (`/api/auth/logout`).
- Transport in the browser: HttpOnly, SameSite=Lax cookie plus a bearer token in
  `localStorage` for fetch calls. Both die at logout.
- Phone capture: `X-Device-Key` header, a 32-byte random key stored in `settings` and shown
  only to authenticated caregivers. Rotating it invalidates all paired phones.
- Roles:

| Role | Permissions |
| --- | --- |
| admin | everything (users, audit, privacy settings) |
| caregiver | view timeline, ask, name people, manage tasks, share media |
| family | view timeline, ask, post messages |
| patient | view own timeline, ask, leave notes (no diagnostics, no naming) |

## What is stored

| Data | Location | Protection |
| --- | --- | --- |
| Audio/photo originals | `data/media/YYYY/MM/DD/` | **Not encrypted**; file-system ACL only |
| SQLite database (transcripts, names, embeddings links, tasks) | `data/comem.db` (+ `-wal`) | **Not encrypted** |
| Admin password (first run) | `data/admin_credentials.txt` | Plain text file; delete after changing the password |
| Audit trail | `audit` table | Append-only by convention; admin can read/export |
| Module databases (voiceprints, face gallery, memory) | each module's own folder | Not encrypted (documented by those modules) |

**COMEM v1 does not encrypt SQLite or media at rest.** Enable Windows BitLocker (or an
encrypted volume) and restrict `COMEM\data` to your Windows account if the device is shared
or portable. This is a stated limitation, not a promise.

## Share links

- Token: 24 random bytes, stored as SHA-256 hash; the plain token exists only in the URL.
- Expiry (default 60 min, max 7 days), use limit (default 10), revocation supported.
- A share exposes **one** source's media or one event's metadata — never the dashboard,
  other events, or the person registry.

## Retention and deletion

- `retention_days` exists in config but is **not enforced by a background job in v1**
  (NOT IMPLEMENTED).
- `CaptureGateway.delete_source()` removes the row and, by default, the media file, and
  writes an audit entry. There is no UI button for it yet (API-level only).
- `memory_core.delete_person` is available in the module but not wired to a COMEM route.

## Logging

- Transcript content is **not** written to application logs
  (`privacy.log_transcript_content: false`).
- Audit entries record actions and IDs, plus small details (e.g. rename from/to, task
  status) — not full conversations.

## Known weaknesses (honest list)

1. No encryption at rest; no key management.
2. The bearer token in `localStorage` is readable by any script on the origin. The app ships
   no third-party scripts, and CSP is not set (NOT IMPLEMENTED).
3. No rate limiting on `/api/auth/login`.
4. The device key is a shared secret; anyone who can read it can upload captures (but cannot
   read data).
5. `uvicorn` runs without TLS. This is acceptable only because it binds to loopback.
6. The audit trail is append-only by convention; a local admin with file access can edit it.
