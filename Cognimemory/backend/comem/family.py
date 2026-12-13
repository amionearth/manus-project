"""Family/caregiver accounts, role permissions, messages and expiring share links."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Any

from .config import Config
from .db import Store
from .ids import iso, new_id, utc_now

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": {"view_timeline", "view_audio", "view_photos", "ask_memory", "name_people",
              "manage_tasks", "delete_memories", "manage_users", "change_privacy", "share_media", "pair_devices"},
    "family": {"view_timeline", "view_audio", "view_photos", "ask_memory", "name_people",
               "manage_tasks", "share_media", "pair_devices"},
    "readonly": {"view_timeline", "view_photos"},
    "patient": {"ask_memory", "view_timeline", "view_photos"},
}
ITERATIONS = 200_000


class AuthError(PermissionError):
    pass


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class FamilyService:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self.session_hours = float(cfg.get("server.session_hours", 12))

    # -- users -----------------------------------------------------------
    def create_user(self, username: str, password: str, role: str, *, display_name: str = "",
                    person_id: str | None = None, actor: str | None = None) -> dict[str, Any]:
        username = username.strip().lower()
        if not username or len(password) < 8:
            raise AuthError("username required and password must be at least 8 characters")
        if role not in ROLE_PERMISSIONS:
            raise AuthError(f"unknown role {role}")
        salt = secrets.token_hex(16)
        user_id = new_id("user")
        try:
            self.store.execute(
                "INSERT INTO family_users(user_id, username, display_name, password_hash, salt, role,"
                " person_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (user_id, username, display_name or username, _hash(password, salt), salt, role,
                 person_id, iso(utc_now())),
            )
        except Exception as exc:
            raise AuthError(f"username already exists: {username}") from exc
        self.store.audit("user.created", user_id=actor, object_type="user", object_id=user_id,
                         detail={"role": role})
        return self.public_user(self.get_user(user_id))

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM family_users WHERE user_id=?", (user_id,))
        return dict(row) if row else None

    def public_user(self, user: dict[str, Any] | None) -> dict[str, Any] | None:
        if not user:
            return None
        return {k: user[k] for k in ("user_id", "username", "display_name", "role", "person_id", "disabled")}

    def login(self, username: str, password: str) -> dict[str, Any]:
        row = self.store.one("SELECT * FROM family_users WHERE username=? AND disabled=0",
                             (username.strip().lower(),))
        if not row or not hmac.compare_digest(_hash(password, row["salt"]), row["password_hash"]):
            self.store.audit("login.failed", detail={"username": username})
            raise AuthError("invalid username or password")
        token = secrets.token_urlsafe(32)
        now = utc_now()
        self.store.execute(
            "INSERT INTO auth_sessions(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
            (_token_hash(token), row["user_id"], iso(now), iso(now + timedelta(hours=self.session_hours))),
        )
        self.store.audit("login.ok", user_id=row["user_id"])
        return {"token": token, "user": self.public_user(dict(row)), "permissions": sorted(ROLE_PERMISSIONS[row["role"]])}

    def logout(self, token: str) -> None:
        self.store.execute("UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?",
                           (iso(utc_now()), _token_hash(token)))

    def authenticate(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        row = self.store.one(
            "SELECT s.*, u.* FROM auth_sessions s JOIN family_users u ON u.user_id=s.user_id"
            " WHERE s.token_hash=?", (_token_hash(token),))
        if not row:
            return None
        if row["revoked_at"] or row["expires_at"] < iso(utc_now()) or row["disabled"]:
            return None
        user = dict(row)
        user["permissions"] = sorted(ROLE_PERMISSIONS[user["role"]])
        return user

    def require(self, user: dict[str, Any] | None, permission: str) -> dict[str, Any]:
        if not user:
            raise AuthError("login required")
        if permission not in ROLE_PERMISSIONS[user["role"]]:
            self.store.audit("permission.denied", user_id=user["user_id"], detail={"permission": permission})
            raise AuthError(f"permission denied: {permission}")
        return user

    def list_users(self) -> list[dict[str, Any]]:
        return [self.public_user(dict(r)) for r in self.store.query(
            "SELECT * FROM family_users ORDER BY role, username")]

    def set_disabled(self, user_id: str, disabled: bool, *, actor: str | None = None) -> None:
        with self.store.transaction() as conn:
            conn.execute("UPDATE family_users SET disabled=? WHERE user_id=?", (1 if disabled else 0, user_id))
            if disabled:
                conn.execute("UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                             (iso(utc_now()), user_id))
        self.store.audit("user.disabled" if disabled else "user.enabled", user_id=actor,
                         object_type="user", object_id=user_id)

    # -- invitation links -------------------------------------------------
    def _invite_public(self, row: dict[str, Any]) -> dict[str, Any]:
        now = iso(utc_now())
        status = "active"
        if row.get("revoked_at"):
            status = "revoked"
        elif row.get("used_at"):
            status = "used"
        elif row.get("expires_at") and row["expires_at"] < now:
            status = "expired"
        return {
            "invite_id": row["invite_id"],
            "token": row["token"],
            "label": row["label"],
            "role": row["role"],
            "person_id": row.get("person_id"),
            "created_at": row["created_at"],
            "expires_at": row.get("expires_at"),
            "revoked_at": row.get("revoked_at"),
            "used_at": row.get("used_at"),
            "status": status,
        }

    def create_invite(self, *, role: str = "family", label: str = "", person_id: str | None = None,
                      days: int = 14, actor: str | None = None) -> dict[str, Any]:
        if role not in ("family", "readonly"):
            raise AuthError("invitations can only create family or view-only accounts")
        invite_id = new_id("invite")
        token = secrets.token_urlsafe(24)
        expires = iso(utc_now() + timedelta(days=max(1, min(int(days), 90))))
        self.store.execute(
            "INSERT INTO invites(invite_id, token, label, role, person_id, created_by, created_at, expires_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (invite_id, token, label.strip(), role, person_id, actor, iso(utc_now()), expires),
        )
        self.store.audit("invite.created", user_id=actor, object_type="invite", object_id=invite_id,
                         detail={"role": role})
        return self._invite_public(dict(self.store.one("SELECT * FROM invites WHERE invite_id=?", (invite_id,))))

    def list_invites(self) -> list[dict[str, Any]]:
        return [self._invite_public(dict(r)) for r in self.store.query(
            "SELECT * FROM invites ORDER BY created_at DESC")]

    def revoke_invite(self, invite_id: str, *, actor: str | None = None) -> dict[str, Any]:
        row = self.store.one("SELECT * FROM invites WHERE invite_id=?", (invite_id,))
        if not row:
            raise AuthError("invitation not found")
        self.store.execute("UPDATE invites SET revoked_at=? WHERE invite_id=?", (iso(utc_now()), invite_id))
        self.store.audit("invite.revoked", user_id=actor, object_type="invite", object_id=invite_id)
        return self._invite_public(dict(self.store.one("SELECT * FROM invites WHERE invite_id=?", (invite_id,))))

    def regenerate_invite(self, invite_id: str, *, days: int = 14,
                          actor: str | None = None) -> dict[str, Any]:
        if not self.store.one("SELECT invite_id FROM invites WHERE invite_id=?", (invite_id,)):
            raise AuthError("invitation not found")
        token = secrets.token_urlsafe(24)
        expires = iso(utc_now() + timedelta(days=max(1, min(int(days), 90))))
        self.store.execute(
            "UPDATE invites SET token=?, expires_at=?, revoked_at=NULL, used_at=NULL, used_by=NULL"
            " WHERE invite_id=?",
            (token, expires, invite_id),
        )
        self.store.audit("invite.regenerated", user_id=actor, object_type="invite", object_id=invite_id)
        return self._invite_public(dict(self.store.one("SELECT * FROM invites WHERE invite_id=?", (invite_id,))))

    def check_invite(self, token: str) -> dict[str, Any]:
        row = self.store.one("SELECT * FROM invites WHERE token=?", (token.strip(),))
        if not row:
            raise AuthError("This invitation link is not valid.")
        invite = self._invite_public(dict(row))
        if invite["status"] != "active":
            raise AuthError(f"This invitation is {invite['status']}.")
        return invite

    def redeem_invite(self, token: str, username: str, password: str,
                      display_name: str = "", actor: str | None = None) -> dict[str, Any]:
        with self.store.transaction() as conn:
            row = conn.execute("SELECT * FROM invites WHERE token=?", (token.strip(),)).fetchone()
            if not row:
                raise AuthError("This invitation link is not valid.")
            invite = self._invite_public(dict(row))
            if invite["status"] != "active":
                raise AuthError(f"This invitation is {invite['status']}.")
            now = iso(utc_now())
            claimed = conn.execute(
                "UPDATE invites SET used_at=?, used_by='pending' WHERE invite_id=?"
                " AND used_at IS NULL AND revoked_at IS NULL AND expires_at>?",
                (now, invite["invite_id"], now),
            )
            if claimed.rowcount != 1:
                raise AuthError("This invitation link has already been used or expired.")
            user = self.create_user(username, password, invite["role"],
                                    display_name=display_name, person_id=invite["person_id"],
                                    actor=actor or "invite")
            conn.execute("UPDATE invites SET used_by=? WHERE invite_id=?",
                         (user["user_id"], invite["invite_id"]))
            self.store.audit("invite.used", user_id=user["user_id"], object_type="invite",
                             object_id=invite["invite_id"])
            return user

    def ensure_admin(self) -> dict[str, Any] | None:
        """First run: create an admin with a random password, written to a local file."""
        if self.store.one("SELECT user_id FROM family_users WHERE role='admin' LIMIT 1"):
            return None
        password = secrets.token_urlsafe(12)
        user = self.create_user("admin", password, "admin", display_name="Primary caregiver")
        cred_path = self.cfg.data_dir / "admin_credentials.txt"
        with open(cred_path, "w", encoding="utf-8") as fh:
            fh.write(f"username: admin\npassword: {password}\ncreated: {iso(utc_now())}\n"
                     "Change this password in the app; delete this file afterwards.\n")
        return {"username": "admin", "password": password, "file": str(cred_path)}

    # -- family sessions and messages ------------------------------------
    def create_session(self, title: str = "Family") -> dict[str, Any]:
        session_id = new_id("session")
        self.store.execute("INSERT INTO family_sessions(session_id, title, created_at) VALUES (?,?,?)",
                           (session_id, title, iso(utc_now())))
        return {"session_id": session_id, "title": title}

    def default_session(self) -> str:
        row = self.store.one("SELECT session_id FROM family_sessions ORDER BY created_at LIMIT 1")
        return row["session_id"] if row else self.create_session()["session_id"]

    def post_message(self, session_id: str, role: str, text: str, *, sender_user_id: str | None = None,
                     source_id: str | None = None) -> dict[str, Any]:
        if role not in ("patient", "family", "caregiver", "AI", "system"):
            raise AuthError("bad role")
        message_id = new_id("message")
        self.store.execute(
            "INSERT INTO messages(message_id, session_id, sender_user_id, role, text, source_id, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (message_id, session_id, sender_user_id, role, text, source_id, iso(utc_now())))
        return self.get_message(message_id)

    def get_message(self, message_id: str) -> dict[str, Any]:
        row = self.store.one(
            "SELECT m.*, u.display_name AS sender_name FROM messages m"
            " LEFT JOIN family_users u ON u.user_id=m.sender_user_id WHERE m.message_id=?", (message_id,))
        return dict(row) if row else {}

    def list_messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return [dict(r) for r in self.store.query(
            "SELECT m.*, u.display_name AS sender_name FROM messages m"
            " LEFT JOIN family_users u ON u.user_id=m.sender_user_id"
            " WHERE m.session_id=? ORDER BY m.created_at DESC LIMIT ?", (session_id, limit))][::-1]

    # -- share links -----------------------------------------------------
    def create_share(self, *, target_type: str, target_id: str, user: dict[str, Any],
                     expires_minutes: int = 60, max_uses: int = 10) -> dict[str, Any]:
        self.require(user, "share_media")
        if target_type not in ("source", "event"):
            raise AuthError("target_type must be source or event")
        token = secrets.token_urlsafe(24)
        share_id = new_id("share")
        now = utc_now()
        self.store.execute(
            "INSERT INTO shares(share_id, token_hash, target_type, target_id, created_by, created_at,"
            " expires_at, max_uses) VALUES (?,?,?,?,?,?,?,?)",
            (share_id, _token_hash(token), target_type, target_id, user["user_id"], iso(now),
             iso(now + timedelta(minutes=expires_minutes)), max_uses))
        self.store.audit("share.created", user_id=user["user_id"], object_type=target_type,
                         object_id=target_id, detail={"expires_minutes": expires_minutes})
        return {"share_id": share_id, "token": token, "expires_in_minutes": expires_minutes}

    def redeem_share(self, token: str) -> dict[str, Any]:
        row = self.store.one("SELECT * FROM shares WHERE token_hash=?", (_token_hash(token),))
        if not row or row["revoked_at"]:
            raise AuthError("share link is invalid or revoked")
        if row["expires_at"] < iso(utc_now()):
            raise AuthError("share link has expired")
        if row["uses"] >= row["max_uses"]:
            raise AuthError("share link has reached its use limit")
        self.store.execute("UPDATE shares SET uses=uses+1 WHERE share_id=?", (row["share_id"],))
        self.store.audit("share.redeemed", object_type=row["target_type"], object_id=row["target_id"])
        return {"target_type": row["target_type"], "target_id": row["target_id"]}

    def revoke_share(self, share_id: str, *, actor: str | None = None) -> None:
        self.store.execute("UPDATE shares SET revoked_at=? WHERE share_id=?", (iso(utc_now()), share_id))
        self.store.audit("share.revoked", user_id=actor, object_type="share", object_id=share_id)

