# Cognimemory — where things stand

## Web app (running now)

- URL: http://localhost:3000 — sign in as `admin` (password in `COMEM\data\admin_credentials.txt`) or click **Create account** to register a family login.
- Backend: FastAPI on 127.0.0.1:8770 (docs at http://127.0.0.1:8770/api/docs).
- Start both: `powershell -ExecutionPolicy Bypass -File C:\Users\LENOVO\Desktop\project\manus\COMEM\start_local.ps1`

Working: login, self-service signup (family role), 13 caregiver pages, patient mode, Ask Memory
(text + browser voice), live SSE updates, photo upload + camera capture, tasks, family messages,
PWA manifest/service worker/offline page.

Device pairing (added 2026-12-13): **Device & Models → Add device** creates a 5-minute QR session,
the phone scans it and opens the HTTPS pairing page, the caregiver approves, and the phone captures
photos and voice notes with a revocable device credential. Same-Wi-Fi mode uses an auto-generated
certificate on port 8771; remote mode uses a real Cloudflare tunnel. Full details and test results
are in `PAIRING.md`.

Not done yet: server-side voice transcription on the phone page (the note is stored and the
existing pipeline handles it), phone PWA install test, role-management UI for approving new family
accounts, desktop-app pairing screen, named Cloudflare tunnel with a custom domain.

## Windows desktop app

- Rebuilt at 08:47 with the AI Setup wizard and Self-test page; repackaged at 09:06 and
  reinstalled to `C:\Program Files\Cognimemory` (verified exe 94,674,009 bytes, 08:47 build).
- Frozen self-check passed: imports ok, 7 Liquid models registered, hardware profile
  `lightweight` (Ryzen 5 7520U, 13.8 GB RAM, 2.3 GB free at check time, no usable VRAM).
- Remaining: MAX overlay, patient-mode polish, Windows notifications/startup toggle verification,
  uninstall-preserves-data re-test.
