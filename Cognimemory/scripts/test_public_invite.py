"""Exercise the running Cognimemory invite flow through its actual public HTTPS tunnel.

Requires a running local app, a healthy public tunnel, and the locally stored owner
credentials. Creates and removes only the uniquely tagged account/invitation used here.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "Cognimemory" / "data"
STATUS_FILE = DATA / "tunnel-status.json"
CREDENTIALS = DATA / "admin_credentials.txt"
DB = DATA / "comem.db"
LOCAL_STATUS = "http://127.0.0.1:8770/api/public/status"


def fail(message: str) -> None:
    raise RuntimeError(message)


def opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar


def request(client, url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with client.open(req, timeout=25) as response:
            return response.status, response.read(), response.headers, response.geturl()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers, exc.geturl()


def cleanup(username: str, invite_id: str | None, user_id: str | None) -> None:
    if not DB.exists():
        return
    with sqlite3.connect(DB, timeout=10) as conn:
        row = conn.execute("SELECT user_id FROM family_users WHERE username=?", (username,)).fetchone()
        target_id = user_id or (row[0] if row else None)
        if target_id:
            conn.execute("DELETE FROM auth_sessions WHERE user_id=?", (target_id,))
            conn.execute("DELETE FROM audit WHERE user_id=? OR object_id=?", (target_id, target_id))
            conn.execute("DELETE FROM family_users WHERE user_id=?", (target_id,))
        if invite_id:
            conn.execute("DELETE FROM audit WHERE object_id=?", (invite_id,))
            conn.execute("DELETE FROM invites WHERE invite_id=?", (invite_id,))
        conn.commit()


def main() -> int:
    if not (CREDENTIALS.is_file() and DB.is_file() and STATUS_FILE.is_file()):
        fail("Local owner credentials, database, or tunnel status file is missing.")
    local, _ = opener()
    code, payload, _, _ = request(local, LOCAL_STATUS)
    if code != 200:
        fail(f"Local tunnel status API returned HTTP {code}.")
    status = json.loads(payload)
    base = (status.get("public_url") or "").rstrip("/")
    if status.get("state") != "connected" or not base.startswith("https://"):
        fail(f"Tunnel is not publicly healthy: {status.get('state')} {base}")
    if "localhost" in base.lower() or "127.0.0.1" in base:
        fail("Tunnel status returned a local address.")

    credentials = {}
    for line in CREDENTIALS.read_text(encoding="utf-8").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            credentials[key.strip().lower()] = value.strip()
    username = credentials.get("username", "")
    password = credentials.get("password", "")
    if not username or not password:
        fail("Owner credential file is not in the expected local format.")

    admin, _ = opener()
    code, payload, _, _ = request(admin, base + "/api/auth/login", "POST",
                                  {"username": username, "password": password})
    if code != 200:
        fail(f"Owner sign-in through public HTTPS failed (HTTP {code}).")
    anonymous, _ = opener()
    code, _, _, _ = request(anonymous, base + "/api/models")
    checks = {"unauthenticated_models_http": code}
    if code != 401:
        fail(f"Unauthenticated model-status endpoint returned HTTP {code}, expected 401.")
    code, _, _, _ = request(anonymous, base + "/api/ask", "POST", {"question": "access-control probe"})
    checks["unauthenticated_ai_http"] = code
    if code != 401:
        fail(f"Unauthenticated AI endpoint returned HTTP {code}, expected 401.")

    test_name = f"tunnelcheck_{int(time.time())}"
    invite_id = None
    user_id = None
    try:
        code, payload, _, _ = request(admin, base + "/api/invites", "POST",
                                      {"label": "Temporary tunnel verification", "role": "readonly", "days": 1})
        if code != 200:
            fail(f"Owner could not create a real invitation through HTTPS (HTTP {code}).")
        invite = json.loads(payload)
        invite_id = invite["invite_id"]
        invitation_url = f"{base}/invite/{invite['token']}"
        code, page, _, final_url = request(admin, invitation_url)
        checks["invite_page_http"] = code
        if code != 200 or final_url != invitation_url or b"localhost" in page.lower():
            fail(f"Invitation page did not load safely (HTTP {code}, final URL {final_url}).")

        code, payload, _, _ = request(admin, base + f"/api/invites/{invite['token']}/check")
        if code != 200 or json.loads(payload).get("status") != "active":
            fail(f"New invitation failed its public validity check (HTTP {code}).")

        family, _ = opener()
        code, payload, headers, _ = request(family, base + f"/api/invites/{invite['token']}/accept", "POST",
                                             {"username": test_name, "password": "TmpTunnelPass-46!", "display_name": "Temporary tunnel check"})
        if code != 200:
            fail(f"Family account acceptance through HTTPS failed (HTTP {code}).")
        accepted = json.loads(payload)
        user_id = accepted["user"]["user_id"]
        set_cookie = " ".join(headers.get_all("Set-Cookie", []))
        if "httponly" not in set_cookie.lower() or "secure" not in set_cookie.lower():
            fail("HTTPS acceptance cookie is missing HttpOnly or Secure.")

        code, payload, _, final_url = request(family, base + "/api/auth/me")
        checks["family_auth_http"] = code
        account = json.loads(payload) if code == 200 else {}
        if code != 200 or account.get("role") != "readonly":
            fail(f"Accepted account did not authenticate as its assigned role (HTTP {code}).")
        if "manage_users" in account.get("permissions", []):
            fail("Read-only account unexpectedly received user-management permission.")
        code, _, _, _ = request(family, base + "/api/invites")
        checks["unauthorized_admin_api_http"] = code
        if code != 403:
            fail(f"Read-only account's admin endpoint returned HTTP {code}, expected 403.")
        code, payload, _, portal_url = request(family, base + "/portal")
        checks["portal_http"] = code
        if code != 200 or "localhost" in portal_url.lower() or b"localhost" in payload.lower():
            fail(f"Family portal did not load safely after sign-in (HTTP {code}, final URL {portal_url}).")

        code, _, _, _ = request(admin, base + f"/api/invites/{invite['token']}/accept", "POST",
                                {"username": test_name + "_again", "password": "TmpTunnelPass-46!", "display_name": "Should not be created"})
        checks["second_redemption_rejected_http"] = code
        if code not in (400, 409):
            fail(f"Second invitation redemption returned HTTP {code}; expected rejection.")

        code, _, _, _ = request(admin, base + f"/api/users/{user_id}/revoke", "POST")
        checks["owner_revoke_http"] = code
        if code != 200:
            fail(f"Owner revocation failed through HTTPS (HTTP {code}).")
        code, _, _, _ = request(family, base + "/api/auth/me")
        checks["revoked_session_rejected_http"] = code
        if code != 401:
            fail(f"Previously active family session was not invalidated (HTTP {code}).")

        print(json.dumps({
            "result": "PASS",
            "public_url": base,
            "invitation_path": "/invite/<unique-token>",
            "invite_page_http": checks["invite_page_http"],
            "family_auth_http": checks["family_auth_http"],
            "portal_http": checks["portal_http"],
            "role_checked": "readonly",
            "unauthorized_admin_api_http": checks["unauthorized_admin_api_http"],
            "unauthenticated_models_http": checks["unauthenticated_models_http"],
            "unauthenticated_ai_http": checks["unauthenticated_ai_http"],
            "second_redemption_rejected_http": checks["second_redemption_rejected_http"],
            "owner_revoke_http": checks["owner_revoke_http"],
            "https_cookie_flags": "Secure; HttpOnly",
            "revoked_session_rejected_http": checks["revoked_session_rejected_http"],
            "localhost_redirect": False,
            "temporary_account": "revoked then removed",
        }, indent=2))
        return 0
    finally:
        cleanup(test_name, invite_id, user_id)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
