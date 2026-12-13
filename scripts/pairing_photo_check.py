"""Real end-to-end check of the phone pairing page and photo upload (no browser automation)."""
import re
import sys

import httpx

BASE_LAN = "https://127.0.0.1:8771"
BASE_LOCAL = "http://127.0.0.1:8770"

phone = httpx.Client(base_url=BASE_LAN, verify=False, timeout=30)
page = phone.get("/pair").text
print("page served, mojibake present:", "â€" in page or "ðŸ" in page)
print("page has device=cred fix:", "device = cred;" in page)

cred = open("data/admin_credentials.txt", encoding="utf-8").read()
user = re.search(r"username[:=]\s*(\S+)", cred).group(1)
pw = re.search(r"password[:=]\s*(\S+)", cred).group(1)

admin = httpx.Client(base_url=BASE_LOCAL, timeout=30)
print("admin login:", admin.post("/api/auth/login", json={"username": user, "password": pw}).status_code)
s = admin.post("/api/pairing/sessions", json={"mode": "lan"}).json()
token = s["url"].split("#t=")[1]
claim = phone.post("/api/pairing/claim", json={"token": token, "name": "Test phone", "platform": "test"}).json()
print("claim:", claim.get("status"), claim.get("session_id"))
print("approve:", admin.post(f"/api/pairing/sessions/{claim['session_id']}/approve", json={"name": "Test phone"}).status_code)
res = phone.get(f"/api/pairing/sessions/{claim['session_id']}/result", params={"claim": claim["claim_secret"]}).json()
print("result:", res.get("status"), "device_token present:", bool(res.get("device_token")))

up = phone.post("/api/capture", headers={"Authorization": "Device " + res["device_token"]},
                files={"file": ("phone.jpg", b"\xff\xd8\xff\xe0test-photo-bytes", "image/jpeg")},
                data={"modality": "photo", "device_id": res["device_id"], "captured_at": __import__("datetime").datetime.now().astimezone().isoformat()})
print("upload:", up.status_code, up.text[:160])
ok = up.status_code in (200, 201) and res.get("device_token") and "â€" not in page
print("RESULT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
