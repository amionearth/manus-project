"""Device pairing: short-lived QR tokens, explicit approval, revocable device credentials.

Flow
----
1. The caregiver creates a pairing session on the laptop. The server stores only a hash of a
   random single-use token and returns a QR code that points at ``/pair#t=<token>``. The token
   lives in the URL fragment so it is never sent to the server in logs or referrers.
2. The phone opens the page, reads the token from the fragment, and posts it to ``claim``. The
   server validates it, records the device name, and returns a second single-use secret that the
   phone keeps in memory.
3. The laptop shows "device detected" and the caregiver approves.
4. The phone polls ``result`` with its claim secret; once approved the server creates a device
   record and returns the device token exactly once. Only its hash is stored.
5. Captures authenticate with ``Authorization: Device <token>`` (or ``X-Device-Token``). Revoking
   a device deletes its hash, so the next upload fails immediately.
"""
from __future__ import annotations

import base64
import hashlib
import io
import secrets
import socket
import time
from datetime import timedelta
from typing import Any

from .config import Config
from .db import Store
from .ids import iso, new_id, utc_now

PAIRING_TTL_SECONDS = 300
PAIRING_STATUSES = {"waiting", "detected", "approved", "paired", "expired", "cancelled", "failed"}
RATE_LIMIT_WINDOW = 60
RATE_LIMIT_MAX = 20


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def local_ip() -> str:
    """Best-effort LAN address of this computer (never localhost)."""
    for target in ("8.8.8.8", "1.1.1.1"):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect((target, 80))
                ip = sock.getsockname()[0]
            finally:
                sock.close()
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    try:
        host = socket.gethostbyname(socket.gethostname())
        if not host.startswith("127."):
            return host
    except OSError:
        pass
    return "127.0.0.1"


def qr_data_url(text: str) -> str:
    import qrcode

    img = qrcode.make(text, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class PairingService:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self._attempts: dict[str, list[float]] = {}

    # -- helpers ---------------------------------------------------------
    def _rate_limited(self, key: str) -> bool:
        now = time.time()
        bucket = [t for t in self._attempts.get(key, []) if now - t < RATE_LIMIT_WINDOW]
        bucket.append(now)
        self._attempts[key] = bucket
        return len(bucket) > RATE_LIMIT_MAX

    def _expire_stale(self) -> None:
        self.store.execute(
            "UPDATE pairing_sessions SET status='expired' WHERE status IN ('waiting','detected')"
            " AND expires_at < ?", (iso(utc_now()),),
        )

    def _session_row(self, session_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM pairing_sessions WHERE session_id=?", (session_id,))
        return dict(row) if row else None

    def _expired(self, row: dict[str, Any]) -> bool:
        return row["expires_at"] < iso(utc_now())

    def base_url(self, request_base: str | None = None) -> str:
        # Explicit override wins: lets a caregiver point phones at the HTTPS port or a tunnel.
        configured = self.store.setting("pairing.base_url") or self.cfg.get("server.public_url", None)
        if configured:
            return str(configured).rstrip("/").replace("{ip}", local_ip())
        if request_base:
            return request_base.rstrip("/")
        scheme = "https" if self.cfg.get("server.tls", False) else "http"
        return f"{scheme}://{local_ip()}:{int(self.cfg.get('server.port', 8770))}"

    # -- laptop side -----------------------------------------------------
    def create_session(self, user_id: str, *, mode: str = "lan",
                       request_base: str | None = None, device_hint: str = "") -> dict[str, Any]:
        self._expire_stale()
        if mode == "remote":
            tunnel = self.store.setting("pairing.tunnel_url")
            if not tunnel:
                raise ValueError("no Cloudflare tunnel is configured yet")
            base = tunnel.rstrip("/")
        else:
            base = self.base_url(request_base)
        token = secrets.token_urlsafe(32)
        session_id = new_id("pair")
        expires = iso(utc_now() + timedelta(seconds=PAIRING_TTL_SECONDS))
        self.store.execute(
            "INSERT INTO pairing_sessions(session_id, token_hash, user_id, mode, base_url, status,"
            " device_name, created_at, expires_at) VALUES (?,?,?,?,?,'waiting',?,?,?)",
            (session_id, _hash(token), user_id, mode, base, device_hint, iso(utc_now()), expires),
        )
        self.store.audit("pairing.created", user_id=user_id, object_type="pairing",
                         object_id=session_id, detail={"mode": mode})
        url = f"{base}/pair#t={token}"
        return {"session_id": session_id, "token": token, "url": url, "qr_data_url": qr_data_url(url),
                "expires_at": expires, "mode": mode, "local_ip": local_ip(),
                "host_name": socket.gethostname()}

    def status(self, session_id: str) -> dict[str, Any]:
        self._expire_stale()
        row = self._session_row(session_id)
        if not row:
            return {"status": "unknown"}
        if row["status"] in ("waiting", "detected") and self._expired(row):
            self.store.execute("UPDATE pairing_sessions SET status='expired' WHERE session_id=?",
                               (session_id,))
            row["status"] = "expired"
        return {"session_id": row["session_id"], "status": row["status"],
                "device_name": row["device_name"], "platform": row["platform"],
                "mode": row["mode"], "expires_at": row["expires_at"]}

    def approve(self, session_id: str, user_id: str) -> dict[str, Any]:
        row = self._session_row(session_id)
        if not row:
            raise ValueError("pairing session not found")
        if row["status"] != "detected":
            raise ValueError(f"cannot approve a session in state '{row['status']}'")
        if self._expired(row):
            self.store.execute("UPDATE pairing_sessions SET status='expired' WHERE session_id=?",
                               (session_id,))
            raise ValueError("pairing session expired")
        self.store.execute(
            "UPDATE pairing_sessions SET status='approved', approved_at=? WHERE session_id=?",
            (iso(utc_now()), session_id),
        )
        self.store.audit("pairing.approved", user_id=user_id, object_type="pairing",
                         object_id=session_id, detail={"device_name": row["device_name"]})
        return self.status(session_id)

    def cancel(self, session_id: str, user_id: str) -> dict[str, Any]:
        self.store.execute(
            "UPDATE pairing_sessions SET status='cancelled' WHERE session_id=?"
            " AND status IN ('waiting','detected','approved')", (session_id,),
        )
        self.store.audit("pairing.cancelled", user_id=user_id, object_type="pairing",
                         object_id=session_id)
        return self.status(session_id)

    # -- phone side ------------------------------------------------------
    def claim(self, token: str, *, device_name: str, platform: str, client_ip: str) -> dict[str, Any]:
        if self._rate_limited(client_ip):
            raise PermissionError("too many pairing attempts; wait a minute and try again")
        self._expire_stale()
        row = self.store.one("SELECT * FROM pairing_sessions WHERE token_hash=?", (_hash(token),))
        if not row:
            raise PermissionError("this pairing code is not valid")
        row = dict(row)
        if row["status"] == "expired" or self._expired(row):
            self.store.execute("UPDATE pairing_sessions SET status='expired' WHERE session_id=?",
                               (row["session_id"],))
            raise PermissionError("this pairing code has expired; create a new one on the computer")
        if row["status"] not in ("waiting", "detected"):
            raise PermissionError(f"this pairing code was already used ({row['status']})")
        claim_secret = secrets.token_urlsafe(32)
        self.store.execute(
            "UPDATE pairing_sessions SET status='detected', device_name=?, platform=?, claim_hash=?,"
            " detected_at=COALESCE(detected_at, ?) WHERE session_id=?",
            (device_name[:80], platform[:80], _hash(claim_secret), iso(utc_now()), row["session_id"]),
        )
        return {"session_id": row["session_id"], "claim_secret": claim_secret,
                "status": "detected", "host_name": socket.gethostname(),
                "mode": row["mode"], "expires_at": row["expires_at"]}

    def result(self, session_id: str, claim_secret: str, client_ip: str) -> dict[str, Any]:
        if self._rate_limited(client_ip):
            raise PermissionError("too many requests")
        row = self._session_row(session_id)
        if not row or not row["claim_hash"] or row["claim_hash"] != _hash(claim_secret):
            raise PermissionError("invalid pairing claim")
        if row["status"] == "paired":
            return {"status": "paired"}  # token was already handed out once
        if row["status"] in ("expired", "cancelled", "failed"):
            return {"status": row["status"]}
        if row["status"] != "approved":
            if self._expired(row):
                self.store.execute("UPDATE pairing_sessions SET status='expired' WHERE session_id=?",
                                   (session_id,))
                return {"status": "expired"}
            return {"status": row["status"]}
        device_token = secrets.token_urlsafe(32)
        device_id = new_id("device")
        self.store.execute(
            "INSERT INTO paired_devices(device_id, user_id, name, platform, token_hash, session_id,"
            " mode, created_at, last_seen) VALUES (?,?,?,?,?,?,?,?,?)",
            (device_id, row["user_id"], row["device_name"] or "Phone", row["platform"],
             _hash(device_token), session_id, row["mode"], iso(utc_now()), iso(utc_now())),
        )
        self.store.execute(
            "UPDATE pairing_sessions SET status='paired', claimed_at=? WHERE session_id=?",
            (iso(utc_now()), session_id),
        )
        self.store.audit("device.paired", user_id=row["user_id"], object_type="device",
                         object_id=device_id, detail={"name": row["device_name"]})
        return {"status": "paired", "device_id": device_id, "device_token": device_token,
                "name": row["device_name"], "mode": row["mode"]}

    # -- device credentials ----------------------------------------------
    def authenticate(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        row = self.store.one(
            "SELECT * FROM paired_devices WHERE token_hash=? AND revoked_at IS NULL", (_hash(token),))
        if not row:
            return None
        device = dict(row)
        self.store.execute("UPDATE paired_devices SET last_seen=? WHERE device_id=?",
                           (iso(utc_now()), device["device_id"]))
        return device

    def touch_upload(self, device_id: str) -> None:
        self.store.execute("UPDATE paired_devices SET last_upload=?, last_seen=? WHERE device_id=?",
                           (iso(utc_now()), iso(utc_now()), device_id))

    def list_devices(self) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM paired_devices ORDER BY created_at DESC")
        return [self.public_device(dict(r)) for r in rows]

    @staticmethod
    def public_device(row: dict[str, Any]) -> dict[str, Any]:
        return {k: row.get(k) for k in ("device_id", "name", "platform", "mode", "created_at",
                                        "last_seen", "last_upload", "revoked_at", "user_id")}

    def rename(self, device_id: str, name: str, user_id: str) -> dict[str, Any]:
        self.store.execute("UPDATE paired_devices SET name=? WHERE device_id=? AND revoked_at IS NULL",
                           (name[:80], device_id))
        self.store.audit("device.renamed", user_id=user_id, object_type="device",
                         object_id=device_id, detail={"name": name[:80]})
        return self.public_device(dict(self.store.one(
            "SELECT * FROM paired_devices WHERE device_id=?", (device_id,))))

    def revoke(self, device_id: str, user_id: str) -> dict[str, Any]:
        self.store.execute(
            "UPDATE paired_devices SET revoked_at=?, token_hash=token_hash || ':revoked:' || ?"
            " WHERE device_id=?", (iso(utc_now()), new_id("r"), device_id),
        )
        self.store.audit("device.revoked", user_id=user_id, object_type="device", object_id=device_id)
        return {"ok": True, "device_id": device_id}
