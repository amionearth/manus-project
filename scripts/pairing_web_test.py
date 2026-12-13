"""Verify the laptop web UI path: session created through the Next.js proxy, phone uses HTTPS."""
import io
import json
import re
import ssl
import time
import urllib.error
import urllib.request

from PIL import Image

from comem.pairing import local_ip

WEB = "http://localhost:3000"
PHONE = f"https://{local_ip()}:8771"
ctx = ssl._create_unverified_context()


def req(url, method="GET", body=None, cookie=None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if cookie:
        headers["Cookie"] = cookie
    r = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                               method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, context=ctx) as res:
            return res.status, json.loads(res.read()), res.headers
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}"), exc.headers


cred = open("data/admin_credentials.txt").read()
user = re.search(r"username[:=]\s*(\S+)", cred).group(1)
pw = re.search(r"password[:=]\s*(\S+)", cred).group(1)
status, _, headers = req(f"{WEB}/api/auth/login", "POST", {"username": user, "password": pw})
cookie = headers["Set-Cookie"].split(";")[0]
print("login", status)

status, session, _ = req(f"{WEB}/api/pairing/sessions", "POST", {"mode": "lan"}, cookie)
print("create", status, "url:", session["url"][:64])
assert session["url"].startswith(PHONE), "QR must point at the HTTPS phone address"

token = re.search(r"t=([^&]+)", session["url"]).group(1)
status, claim, _ = req(f"{PHONE}/api/pairing/claim", "POST",
                       {"token": token, "name": "Browser phone", "platform": "test"})
print("claim over https", status, claim.get("status"), claim.get("host_name"))

status, st, _ = req(f"{WEB}/api/pairing/sessions/{session['session_id']}", cookie=cookie)
print("laptop status", st["status"], st.get("device_name"))
status, _, _ = req(f"{WEB}/api/pairing/sessions/{session['session_id']}/approve", "POST", {}, cookie)
print("approve", status)
status, res, _ = req(f"{PHONE}/api/pairing/sessions/{session['session_id']}/result?claim={claim['claim_secret']}")
print("result", status, res.get("status"))

buf = io.BytesIO()
Image.new("RGB", (200, 150), (200, 100, 50)).save(buf, format="JPEG")
boundary = "----x" + str(int(time.time()))
body = io.BytesIO()
for k, v in {"modality": "photo", "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
             "device_id": "x"}.items():
    body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"p.jpg\"\r\n"
           "Content-Type: image/jpeg\r\n\r\n".encode())
body.write(buf.getvalue())
body.write(f"\r\n--{boundary}--\r\n".encode())
r = urllib.request.Request(f"{PHONE}/api/capture", data=body.getvalue(), method="POST",
                           headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                    "Authorization": "Device " + res["device_token"]})
with urllib.request.urlopen(r, context=ctx) as resp:
    print("upload over https", resp.status, json.loads(resp.read())["source_id"])
