"""Remote-mode test: pairing through the real Cloudflare quick tunnel URL."""
import io
import json
import re
import time
import urllib.request

from PIL import Image

WEB = "http://localhost:3000"
TUNNEL = "https://sensor-psp-buys-monsters.trycloudflare.com"


def req(url, method="GET", body=None, cookie=None, raw=None, headers=None):
    hdrs = dict(headers or {})
    if body is not None:
        hdrs["Content-Type"] = "application/json"
    if cookie:
        hdrs["Cookie"] = cookie
    r = urllib.request.Request(url, data=raw if raw is not None else (json.dumps(body).encode() if body is not None else None),
                               method=method, headers=hdrs)
    with urllib.request.urlopen(r, timeout=30) as res:
        return res.status, res.read()


cred = open("data/admin_credentials.txt").read()
user = re.search(r"username[:=]\s*(\S+)", cred).group(1)
pw = re.search(r"password[:=]\s*(\S+)", cred).group(1)
_, body = req(f"{WEB}/api/auth/login", "POST", {"username": user, "password": pw})
cookie = None
# fetch cookie again with headers
r = urllib.request.Request(f"{WEB}/api/auth/login", data=json.dumps({"username": user, "password": pw}).encode(),
                           method="POST", headers={"Content-Type": "application/json"})
with urllib.request.urlopen(r) as res:
    cookie = res.headers["Set-Cookie"].split(";")[0]

status, body = req(f"{WEB}/api/pairing/sessions", "POST", {"mode": "remote"}, cookie)
session = json.loads(body)
print("remote session", status, session["url"][:70])
assert session["url"].startswith(TUNNEL), "remote QR must use the tunnel hostname"

token = re.search(r"t=([^&]+)", session["url"]).group(1)
status, body = req(f"{TUNNEL}/pair")
print("pair page via tunnel", status, len(body))

status, body = req(f"{TUNNEL}/api/pairing/claim", "POST", {"token": token, "name": "Remote phone", "platform": "test"})
claim = json.loads(body)
print("claim via tunnel", status, claim.get("status"))

req(f"{WEB}/api/pairing/sessions/{session['session_id']}/approve", "POST", {}, cookie)
status, body = req(f"{TUNNEL}/api/pairing/sessions/{session['session_id']}/result?claim={claim['claim_secret']}")
result = json.loads(body)
print("result via tunnel", status, result.get("status"))

buf = io.BytesIO()
Image.new("RGB", (160, 120), (90, 140, 90)).save(buf, format="JPEG")
boundary = "----r" + str(int(time.time()))
parts = io.BytesIO()
for k, v in {"modality": "photo", "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"), "device_id": "x"}.items():
    parts.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
parts.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"remote.jpg\"\r\n"
            "Content-Type: image/jpeg\r\n\r\n".encode())
parts.write(buf.getvalue())
parts.write(f"\r\n--{boundary}--\r\n".encode())
status, body = req(f"{TUNNEL}/api/capture", "POST", raw=parts.getvalue(),
                   headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                            "Authorization": "Device " + result["device_token"]})
print("upload via tunnel", status, json.loads(body)["source_id"])
