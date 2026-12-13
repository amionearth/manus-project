"""End-to-end test of the device pairing lifecycle against a running COMEM backend.

This exercises the real HTTP API and the real SQLite database. It uses a synthetic HTTP
client instead of a physical phone, so the phone-hardware steps are marked NOT TESTED in the
report this script prints.
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8770"
ROOT = Path(__file__).resolve().parent.parent
results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, "PASS" if ok else "FAIL", detail))
    print(("PASS " if ok else "FAIL ") + name + (" — " + detail if detail else ""))


def request(method: str, path: str, body=None, headers=None, raw=None, cookie=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    hdrs = {"Content-Type": "application/json"} if body is not None else {}
    hdrs.update(headers or {})
    if cookie:
        hdrs["Cookie"] = cookie
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req) as res:
            payload = res.read()
            ctype = res.headers.get("Content-Type", "")
            return res.status, (json.loads(payload) if "json" in ctype else payload), res.headers
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            return exc.code, json.loads(payload), exc.headers
        except Exception:
            return exc.code, {"raw": payload[:200]}, exc.headers


def admin_cookie() -> str:
    creds = (ROOT / "data" / "admin_credentials.txt").read_text(encoding="utf-8")
    user = re.search(r"username[:=]\s*(\S+)", creds).group(1)
    pw = re.search(r"password[:=]\s*(\S+)", creds).group(1)
    status, data, headers = request("POST", "/api/auth/login", {"username": user, "password": pw})
    assert status == 200, data
    return headers["Set-Cookie"].split(";")[0]


def multipart(fields: dict[str, str], file_field: str, filename: str, blob: bytes, mime: str):
    boundary = "----comemtest" + str(int(time.time() * 1000))
    out = io.BytesIO()
    for key, value in fields.items():
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
              f"Content-Type: {mime}\r\n\r\n".encode())
    out.write(blob)
    out.write(f"\r\n--{boundary}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def capture(token: str, modality: str, blob: bytes, filename: str, mime: str):
    body, ctype = multipart({"modality": modality, "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                             "device_id": "test"}, "file", filename, blob, mime)
    headers = {"Content-Type": ctype}
    if token:
        headers["Authorization"] = "Device " + token
    return request("POST", "/api/capture", raw=body, headers=headers)


def jpeg_bytes() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (23, 107, 103)).save(buf, format="JPEG")
    return buf.getvalue()


def pair_phone(cookie: str, name: str = "Test phone", approve: bool = True) -> dict:
    status, session, _ = request("POST", "/api/pairing/sessions", {"mode": "lan"}, cookie=cookie)
    assert status == 200, session
    token = session["token"]
    check("pairing session created", bool(session.get("qr_data_url", "").startswith("data:image/png")) and "t=" in session["url"],
          f"session {session['session_id']}")
    status, claim, _ = request("POST", "/api/pairing/claim", {"token": token, "name": name, "platform": "test"})
    assert status == 200, claim
    status, st, _ = request("GET", f"/api/pairing/sessions/{session['session_id']}", cookie=cookie)
    check("laptop sees device detected", st["status"] == "detected", st["status"])
    if approve:
        status, appr, _ = request("POST", f"/api/pairing/sessions/{session['session_id']}/approve", {}, cookie=cookie)
        assert status == 200, appr
    status, result, _ = request("GET", f"/api/pairing/sessions/{session['session_id']}/result?claim={claim['claim_secret']}")
    return {"session": session, "claim": claim, "result": result, "status": status}


def main() -> int:
    cookie = admin_cookie()
    check("admin login", True)

    # 1. Happy path
    paired = pair_phone(cookie)
    ok = paired["status"] == 200 and paired["result"].get("status") == "paired" and paired["result"].get("device_token")
    check("approval issues device token", bool(ok), paired["result"].get("status", "?"))
    device_token = paired["result"].get("device_token", "")

    status, devices, _ = request("GET", "/api/devices", cookie=cookie)
    check("device appears in device list", status == 200 and any(d["device_id"] == paired["result"]["device_id"] for d in devices))

    # 2. Photo capture with the device credential
    status, env, _ = capture(device_token, "photo", jpeg_bytes(), "pair_test.jpg", "image/jpeg")
    check("photo upload with device token", status == 200 and env.get("source_id"), str(status))
    if status == 200:
        media = ROOT / "data" / "media" / env["media_path"]
        check("photo file stored on disk", media.exists() and media.stat().st_size > 0, str(media))
        check("capture attributed to paired device", env.get("device_id") == paired["result"]["device_id"],
              str(env.get("device_id")))

    # 3. Audio capture
    wav = b"RIFF" + (36 + 1600).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little") + \
          (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (8000).to_bytes(4, "little") + \
          (8000).to_bytes(4, "little") + (1).to_bytes(2, "little") + (8).to_bytes(2, "little") + \
          b"data" + (1600).to_bytes(4, "little") + bytes([128]) * 1600
    status, env_audio, _ = capture(device_token, "audio", wav, "pair_test.wav", "audio/wav")
    check("audio upload with device token", status == 200 and env_audio.get("source_id"), str(status))

    # 4. Bad credentials
    status, _, _ = capture("not-a-real-token", "photo", jpeg_bytes(), "bad.jpg", "image/jpeg")
    check("upload with invalid token rejected", status == 401, str(status))

    # 5. Single-use token
    status, again, _ = request("POST", "/api/pairing/claim", {"token": paired["session"]["token"], "name": "Replay"})
    check("pairing token is single-use", status == 403, str(status))

    # 6. Invalid token
    status, _, _ = request("POST", "/api/pairing/claim", {"token": "bogus-token", "name": "X"})
    check("invalid pairing token rejected", status == 403, str(status))

    # 7. Expired session
    status, session2, _ = request("POST", "/api/pairing/sessions", {"mode": "lan"}, cookie=cookie)
    status, claim2, _ = request("POST", "/api/pairing/claim", {"token": session2["token"], "name": "Late phone"})
    check("second device detected", status == 200)
    # Force expiry in the real database
    import sqlite3
    db = sqlite3.connect(ROOT / "data" / "comem.db")
    db.execute("UPDATE pairing_sessions SET expires_at=? WHERE session_id=?", ("2000-01-01T00:00:00+00:00", session2["session_id"]))
    db.commit(); db.close()
    status, result2, _ = request("GET", f"/api/pairing/sessions/{session2['session_id']}/result?claim={claim2['claim_secret']}")
    check("expired pairing rejected at result", result2.get("status") == "expired", str(result2.get("status")))
    status, appr2, _ = request("POST", f"/api/pairing/sessions/{session2['session_id']}/approve", {}, cookie=cookie)
    check("cannot approve expired session", status == 409, str(status))

    # 8. Two independent devices
    paired_b = pair_phone(cookie, name="Second phone")
    check("two devices pair independently", paired_b["status"] == 200 and paired_b["result"].get("status") == "paired")
    status, devices, _ = request("GET", "/api/devices", cookie=cookie)
    active = [d for d in devices if not d["revoked_at"]]
    check("both devices listed", len(active) >= 2, f"{len(active)} active")

    # 9. Revocation
    status, _, _ = request("POST", f"/api/devices/{paired['result']['device_id']}/revoke", {}, cookie=cookie)
    check("revoke returns ok", status == 200)
    status, _, _ = capture(device_token, "photo", jpeg_bytes(), "revoked.jpg", "image/jpeg")
    check("revoked device upload rejected", status == 401, str(status))
    status, _, _ = capture(paired_b["result"]["device_token"], "photo", jpeg_bytes(), "still_ok.jpg", "image/jpeg")
    check("other device still works after revoke", status == 200, str(status))

    # 10. QR page reachable
    status, page, _ = request("GET", "/pair")
    check("phone pairing page served", status == 200 and b"Connect this phone" in page)

    print("\nSUMMARY", json.dumps({"pass": sum(1 for r in results if r[1] == "PASS"),
                                   "fail": sum(1 for r in results if r[1] == "FAIL"),
                                   "not_tested": ["real phone camera capture", "real phone microphone recording",
                                                  "iOS Safari permission prompts", "Cloudflare tunnel"]}, indent=2))
    return 0 if all(r[1] == "PASS" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
