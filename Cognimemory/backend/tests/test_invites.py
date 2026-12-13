"""Invitation links: create, copy, revoke, regenerate, redeem, permissions."""
from __future__ import annotations

import pytest

from comem.family import AuthError


def admin(svc):
    svc.family.ensure_admin()
    return svc.family.list_users()[0]


def test_create_list_and_redeem_invite(svc):
    owner = admin(svc)
    invite = svc.family.create_invite(label="Nikhil (son)", role="family", actor=owner["user_id"])
    assert invite["status"] == "active"
    assert len(invite["token"]) > 20

    listed = svc.family.list_invites()
    assert [i["invite_id"] for i in listed] == [invite["invite_id"]]

    user = svc.family.redeem_invite(invite["token"], "nikhil", "StrongPass1", display_name="Nikhil")
    assert user["role"] == "family"
    assert user["username"] == "nikhil"
    session = svc.family.login("nikhil", "StrongPass1")
    assert "ask_memory" in session["permissions"]

    after = svc.family.list_invites()[0]
    assert after["status"] == "used"
    assert after["used_at"]
    with pytest.raises(AuthError):
        svc.family.redeem_invite(invite["token"], "other", "StrongPass2")


def test_revoke_and_regenerate(svc):
    owner = admin(svc)
    invite = svc.family.create_invite(label="Cousin", actor=owner["user_id"])
    revoked = svc.family.revoke_invite(invite["invite_id"], actor=owner["user_id"])
    assert revoked["status"] == "revoked"
    with pytest.raises(AuthError):
        svc.family.check_invite(invite["token"])

    fresh = svc.family.regenerate_invite(invite["invite_id"], actor=owner["user_id"])
    assert fresh["status"] == "active"
    assert fresh["token"] != invite["token"]
    with pytest.raises(AuthError):
        svc.family.check_invite(invite["token"])
    assert svc.family.check_invite(fresh["token"])["status"] == "active"


def test_readonly_invite_gets_limited_permissions(svc):
    owner = admin(svc)
    invite = svc.family.create_invite(label="Friend", role="readonly", actor=owner["user_id"])
    user = svc.family.redeem_invite(invite["token"], "friend", "StrongPass1")
    assert user["role"] == "readonly"
    session = svc.family.login("friend", "StrongPass1")
    assert "view_photos" in session["permissions"]
    assert "manage_tasks" not in session["permissions"]
    assert "manage_users" not in session["permissions"]


def test_invite_cannot_grant_admin(svc):
    owner = admin(svc)
    with pytest.raises(AuthError):
        svc.family.create_invite(role="admin", actor=owner["user_id"])
    with pytest.raises(AuthError):
        svc.family.create_invite(role="patient", actor=owner["user_id"])


def test_duplicate_username_is_rejected(svc):
    owner = admin(svc)
    invite = svc.family.create_invite(label="Dup", actor=owner["user_id"])
    svc.family.redeem_invite(invite["token"], "same", "StrongPass1")
    other = svc.family.create_invite(label="Dup2", actor=owner["user_id"])
    with pytest.raises(AuthError):
        svc.family.redeem_invite(other["token"], "same", "StrongPass1")


def test_api_enforces_manage_users(tmp_path):
    from fastapi.testclient import TestClient

    from comem.api import create_app
    from comem.service import ComemService
    from conftest import write_config

    service = ComemService(write_config(tmp_path), start_background=False)
    try:
        client = TestClient(create_app(service))
        service.family.ensure_admin()
        owner = service.family.list_users()[0]
        # create a family account directly (admin password is random)
        service.family.create_user("helper", "StrongPass1", "family")
        login = client.post("/api/auth/login", json={"username": "helper", "password": "StrongPass1"})
        assert login.status_code == 200
        assert client.get("/api/invites").status_code == 403

        invite = service.family.create_invite(label="Guest", actor=owner["user_id"])
        check = client.get(f"/api/invites/{invite['token']}/check")
        assert check.status_code == 200
        assert check.json()["status"] == "active"
        accept = client.post(f"/api/invites/{invite['token']}/accept",
                             json={"username": "guest", "password": "StrongPass9", "display_name": "Guest"})
        assert accept.status_code == 200
        me = client.get("/api/auth/me")
        assert me.json()["username"] == "guest"
        assert client.get("/api/invites").status_code == 403
    finally:
        service.stop()
