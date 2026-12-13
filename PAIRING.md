# Cognimemory — Phone pairing and device capture

This document describes the pairing system as built, not as planned. It is accurate as of
2026-12-13 and supersedes the earlier placeholder section in `USER_GUIDE.md`.

## How pairing works

1. **Laptop creates a session.** On `http://localhost:3000/device`, the caregiver chooses a
   connection mode (**Same Wi-Fi** or **Remote**) and clicks **Add device**. The backend creates a
   `pairing_sessions` row holding only a SHA-256 hash of a 256-bit random token, valid for 5
   minutes and usable once. It returns a QR code whose content is
   `https://<host>/pair#t=<token>`. The token sits in the URL fragment, so it is not sent to the
   server in logs or referrer headers.
2. **Phone opens the page.** `/pair` reads the token from the fragment and posts it to
   `/api/pairing/claim`. The server validates it, records the phone's reported name and platform,
   marks the session `detected`, and returns a second single-use secret held only in the phone's
   session storage.
3. **Caregiver approves.** The laptop polls the session every 2 seconds, shows
   "Device detected — approve it", and the caregiver presses **Approve**.
4. **Phone receives its credential.** The phone polls `/api/pairing/sessions/{id}/result` with its
   claim secret. Once approved, the server creates a `paired_devices` row and returns the device
   token exactly once. The phone stores it and switches to the capture screen.
5. **Capture.** Photos and voice notes upload to the existing `/api/capture` endpoint with
   `Authorization: Device <token>`. The server stores the capture under the device's id, records
   the upload time, and the existing processing pipeline picks it up unchanged.

## Security properties

| Property | Implementation |
|---|---|
| Token randomness | `secrets.token_urlsafe(32)` (256 bits) |
| Storage | Only SHA-256 hashes of pairing tokens, claim secrets and device tokens are stored |
| Expiry | 5 minutes, enforced on claim, status, approve and result |
| Single use | Session status machine (`waiting → detected → approved → paired`); replay returns 403 |
| Approval | Required from an authenticated `manage_users` account; phone cannot self-approve |
| Revocation | `POST /api/devices/{id}/revoke` invalidates the hash immediately; next upload gets 401 |
| Rate limiting | 20 pairing calls per IP per minute |
| Logging | Raw tokens are never written to logs, audit details or QR images |
| QR content | Pairing URL and temporary token only; never the device credential or admin password |
| Account binding | Sessions belong to the creating user; only that account (or another admin) can approve |

## Connection modes

**Same Wi-Fi (default).** The QR points at the HTTPS backend on port 8771. The LAN address comes
from a UDP route probe (`comem.pairing.local_ip`), which skips virtual adapters and `localhost`.
The certificate is generated automatically for that address and regenerated when the address
changes. Phones must accept the self-signed certificate once.

**Remote.** The QR points at a Cloudflare tunnel hostname stored in the setting
`pairing.tunnel_url`. Start a quick tunnel with:

```powershell
cloudflared tunnel --url http://localhost:8770
```

then store the printed URL:

```powershell
python -c "from comem.service import ComemService as S; s=S(start_background=False); s.store.set_setting('pairing.tunnel_url','https://your-name.trycloudflare.com'); s.stop()"
```

Remote mode returns HTTP 409 "no Cloudflare tunnel is configured yet" until that setting exists —
it never invents a URL. For a permanent address, configure a named tunnel with your own domain in
the Cloudflare dashboard and store that hostname instead.

## API endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/pairing/sessions` | admin | Create a session, returns QR data URL |
| GET | `/api/pairing/sessions/{id}` | admin | Laptop status polling |
| POST | `/api/pairing/sessions/{id}/approve` | admin | Approve the detected phone |
| POST | `/api/pairing/sessions/{id}/cancel` | admin | Cancel |
| POST | `/api/pairing/claim` | public (token) | Phone validates the QR token |
| GET | `/api/pairing/sessions/{id}/result?claim=` | public (claim secret) | Phone collects its device token once approved |
| GET | `/api/devices` | admin | List paired devices |
| PATCH | `/api/devices/{id}` | admin | Rename |
| POST | `/api/devices/{id}/revoke` | admin | Revoke immediately |
| GET | `/pair` | public | Phone pairing/capture page |

`POST /api/capture` now accepts, in order: a logged-in session cookie, `Authorization: Device
<token>`, `X-Device-Token`, or the legacy `X-Device-Key`. Existing capture clients keep working.

## Database

Schema version 2 adds:

- `pairing_sessions(session_id, token_hash, claim_hash, user_id, mode, base_url, status,
  device_name, platform, created_at, expires_at, detected_at, approved_at, claimed_at)`
- `paired_devices(device_id, user_id, name, platform, token_hash, session_id, mode, created_at,
  last_seen, last_upload, revoked_at)`

Migration is automatic on startup and idempotent.

## Phone capture page

`comem/ui/pair.html` is a single mobile page: it validates the code, shows the computer name,
waits for approval, then offers a large **Photo** button (rear camera via `getUserMedia` +
canvas) and a hold-to-talk **Voice note** button. It picks a MediaRecorder MIME type the device
supports (`audio/webm` on Android/Chrome, `audio/mp4` on iOS Safari), shows upload progress,
reports the last successful sync, and has a **Disconnect** button that clears local credentials.
A 401 response tells the user the phone was disconnected and asks for a new code.

## How to connect a phone

1. Keep the laptop and phone on the same Wi-Fi.
2. Run `start_local.ps1` (starts HTTP 8770, HTTPS 8771 and the web app).
3. On the laptop open `http://localhost:3000/device` → **Add device** → **Same Wi-Fi**.
4. On the phone, scan the QR code; accept the certificate warning once
   (iOS: Settings → General → About → Certificate Trust Settings → enable full trust).
5. Tap **Pair this phone**, then press **Approve** on the laptop.
6. Use the photo and voice buttons. Captures appear in Photos/Timeline.

For remote phones, choose **Remote** and follow the tunnel instructions above.

## Tests actually run

All tests below ran against the real FastAPI app and the real SQLite database
(`scripts/pairing_smoke.py`, `scripts/pairing_web_test.py`, `scripts/pairing_remote_test.py`).
They use a synthetic HTTP client, not a physical phone.

| Test | Result |
|---|---|
| Session creation returns a PNG QR and token URL | PASS |
| Claim marks the session detected and laptop sees the device name | PASS |
| Approve issues a device token exactly once | PASS |
| Device appears in `/api/devices` | PASS |
| Photo upload with device token; file exists on disk; attributed to the device | PASS |
| Audio upload with device token | PASS |
| Invalid device token rejected (401) | PASS |
| Pairing token replay rejected (403) | PASS |
| Invalid pairing token rejected (403) | PASS |
| Expired session rejected at result and approve (409) | PASS |
| Two devices pair independently | PASS |
| Revocation blocks the next upload (401) while the other device still works | PASS |
| Pairing page served | PASS |
| Full web path: session via Next.js proxy, claim/upload over HTTPS | PASS |
| QR points at the HTTPS LAN address, never localhost | PASS |
| Remote mode through a real Cloudflare quick tunnel (claim, approve, upload) | PASS |
| Device keeps working after a backend restart | PASS |
| Duplicate photo upload deduplicated | PASS |
| Real phone camera capture | NOT TESTED (no phone attached to this session) |
| Real phone microphone recording and iOS permission prompts | NOT TESTED |
| Windows Firewall prompt on first phone connection | NOT TESTED (needs a phone) |
| Named Cloudflare tunnel with a custom domain | BLOCKED BY CONFIGURATION (no domain/account credentials) |

## Known limitations

- The self-signed certificate must be accepted on each phone; iOS additionally needs full trust
  before Safari will grant camera and microphone access.
- The pairing screen polls every 2 seconds; there is no WebSocket push yet.
- Quick tunnels get a new hostname each time they start; update `pairing.tunnel_url` when they do.
- The desktop PySide6 app does not yet embed the pairing screen; it is available in the web app.
