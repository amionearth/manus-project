"""Local HTTP API. Every personal-data route requires authentication and a role permission."""
from __future__ import annotations

import mimetypes
import asyncio
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import jobs
from . import nightly
from . import person_folders
from . import public_access
from . import voice_review
from .family import AuthError
from .ids import iso, new_id, utc_now
from .service import ComemService

REPO_ROOT = Path(__file__).resolve().parents[2]
# The phone capture page lives in <repo>/phone; legacy static pages stay in comem/ui.
PHONE_DIR = REPO_ROOT / "phone"
STATIC = PHONE_DIR if (PHONE_DIR / "pair.html").is_file() else Path(__file__).resolve().parent / "ui"


class LoginBody(BaseModel):
    username: str
    password: str


class RegisterBody(BaseModel):
    username: str
    password: str
    display_name: str = ""


class PairBody(BaseModel):
    mode: str = "lan"


class ClaimBody(BaseModel):
    token: str
    name: str = "Phone"
    platform: str = ""


class RenameBody(BaseModel):
    name: str


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    page: str | None = Field(default=None, max_length=40)


class TaskEditBody(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    notes: str | None = None
    due_local: str | None = None


class RenameChatBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    relation: str = ""


class LinkBody(BaseModel):
    module: str
    external_id: str
    external_label: str = ""
    confidence: float = 0.5
    confirmed: bool = False


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    due_local: str | None = None
    notes: str = ""


class AckBody(BaseModel):
    kind: str = "acknowledged"


class SnoozeBody(BaseModel):
    minutes: int = 10


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None


class UserBody(BaseModel):
    username: str
    password: str
    role: str = "family"
    display_name: str = ""


class InviteBody(BaseModel):
    label: str = ""
    role: str = "family"
    person_id: str | None = None
    days: int = 14


class AcceptInviteBody(BaseModel):
    username: str
    password: str
    display_name: str = ""


class ShareBody(BaseModel):
    target_type: str
    target_id: str
    minutes: int = 60


class ProcessingBody(BaseModel):
    enabled: bool | None = None
    start: str | None = None
    end: str | None = None


class FaceAssignBody(BaseModel):
    person_id: str | None = None


class SpeakerLabelBody(BaseModel):
    speaker_key: str
    person_id: str | None = None
    name: str | None = None
    relation: str = ""


def create_app(service: ComemService | None = None) -> FastAPI:
    svc = service or ComemService()
    app = FastAPI(title="COMEM", version="0.1.0", docs_url="/api/docs", redoc_url=None)
    app.state.service = svc

    def token_from(request: Request) -> str | None:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return request.cookies.get("comem_token")

    def current_user(request: Request) -> dict[str, Any]:
        user = svc.family.authenticate(token_from(request))
        if not user:
            raise HTTPException(status_code=401, detail="login required")
        return user

    def need(permission: str):
        def dep(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
            try:
                return svc.family.require(user, permission)
            except AuthError as exc:
                friendly = {
                    "pair_devices": "Only a family member or caregiver can pair a phone.",
                }.get(permission)
                raise HTTPException(status_code=403, detail=friendly or str(exc))
        return dep

    def secure_cookie(request: Request, response: Response, token: str, hours: int) -> None:
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
        response.set_cookie("comem_token", token, httponly=True, secure=secure,
                            samesite="lax", max_age=hours * 3600, path="/")

    @app.exception_handler(AuthError)
    async def auth_error(_: Request, exc: AuthError):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    # -- health & auth ---------------------------------------------------
    @app.get("/api/health")
    def health():
        return svc.health()

    @app.get("/api/public/status")
    def public_status():
        return public_access.status(svc.cfg)

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, response: Response):
        try:
            result = svc.family.login(body.username, body.password)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        # Cookie lets <audio>/<img> evidence URLs authenticate without custom headers.
        hours = int(float(svc.cfg.get("server.session_hours", 12)))
        secure_cookie(request, response, result["token"], hours)
        return result

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        token = token_from(request)
        if token:
            svc.family.logout(token)
        response.delete_cookie("comem_token")
        return {"ok": True}

    @app.post("/api/auth/register")
    def register(body: RegisterBody, request: Request, response: Response):
        if not svc.cfg.get("server.allow_registration", True):
            raise HTTPException(status_code=403, detail="registration is disabled")
        try:
            user = svc.family.create_user(body.username, body.password, "family",
                                          display_name=body.display_name, actor="self-register")
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        result = svc.family.login(body.username, body.password)
        hours = int(float(svc.cfg.get("server.session_hours", 12)))
        secure_cookie(request, response, result["token"], hours)
        return result | {"user": user}

    @app.get("/api/auth/me")
    def me(user: dict[str, Any] = Depends(current_user)):
        return svc.family.public_user(user) | {"permissions": user["permissions"]}

    # -- device pairing --------------------------------------------------
    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    @app.post("/api/pairing/sessions")
    def pairing_create(request: Request, body: PairBody,
                       user: dict[str, Any] = Depends(need("pair_devices"))):
        base = str(request.base_url).rstrip("/")
        try:
            return svc.pairing.create_session(user["user_id"], mode=body.mode, request_base=base)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.get("/api/pairing/sessions/{session_id}")
    def pairing_status(session_id: str, user: dict[str, Any] = Depends(need("pair_devices"))):
        return svc.pairing.status(session_id)

    @app.post("/api/pairing/sessions/{session_id}/approve")
    def pairing_approve(session_id: str, user: dict[str, Any] = Depends(need("pair_devices"))):
        try:
            return svc.pairing.approve(session_id, user["user_id"])
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.post("/api/pairing/sessions/{session_id}/cancel")
    def pairing_cancel(session_id: str, user: dict[str, Any] = Depends(need("pair_devices"))):
        return svc.pairing.cancel(session_id, user["user_id"])

    @app.post("/api/pairing/claim")
    def pairing_claim(request: Request, body: ClaimBody):
        try:
            return svc.pairing.claim(body.token, device_name=body.name, platform=body.platform,
                                     client_ip=client_ip(request))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    @app.get("/api/pairing/sessions/{session_id}/result")
    def pairing_result(session_id: str, request: Request, claim: str):
        try:
            return svc.pairing.result(session_id, claim, client_ip(request))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    @app.get("/api/devices")
    def devices(user: dict[str, Any] = Depends(need("pair_devices"))):
        return svc.pairing.list_devices()

    @app.patch("/api/devices/{device_id}")
    def device_rename(device_id: str, body: RenameBody,
                      user: dict[str, Any] = Depends(need("pair_devices"))):
        return svc.pairing.rename(device_id, body.name, user["user_id"])

    @app.post("/api/devices/{device_id}/revoke")
    def device_revoke(device_id: str, user: dict[str, Any] = Depends(need("pair_devices"))):
        return svc.pairing.revoke(device_id, user["user_id"])

    @app.get("/pair", response_class=HTMLResponse)
    def pair_page():
        return page("pair.html")

    # -- capture ---------------------------------------------------------
    @app.post("/api/capture")
    async def capture(request: Request,
                      file: UploadFile = File(...),
                      modality: str = Form(...),
                      captured_at: str = Form(...),
                      device_id: str = Form("phone"),
                      timezone_name: str | None = Form(None),
                      remember_this: bool = Form(False),
                      x_device_key: str | None = Header(None),
                      authorization: str | None = Header(None),
                      x_device_token: str | None = Header(None)):
        user = svc.family.authenticate(token_from(request))
        bearer = ""
        if authorization and authorization.lower().startswith("device "):
            bearer = authorization[7:].strip()
        device = svc.pairing.authenticate(bearer or x_device_token)
        if not user and not device and x_device_key != svc.device_key:
            raise HTTPException(status_code=401, detail="device key or login required")
        if device:
            device_id = device["device_id"]
        data = await file.read()
        meta = {"remember_this": remember_this} if remember_this else {}
        if device:
            meta["paired_device"] = {"device_id": device["device_id"], "name": device["name"],
                                     "mode": device["mode"]}
        try:
            env = svc.capture(device_id=device_id, modality=modality, filename=file.filename or "upload",
                              data=data, captured_at=captured_at, timezone_name=timezone_name,
                              metadata=meta)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if device:
            svc.pairing.touch_upload(device["device_id"])
        return env

    # -- events / people -------------------------------------------------
    @app.get("/api/dashboard")
    def dashboard(user: dict[str, Any] = Depends(need("view_timeline"))):
        return svc.dashboard()

    @app.get("/api/stream")
    async def stream(request: Request, user: dict[str, Any] = Depends(current_user)):
        """Server-Sent Events heartbeat with cheap counters so the web UI can refresh live."""
        async def gen():
            last = None
            while True:
                if await request.is_disconnected():
                    break
                try:
                    events = svc.list_events(limit=200) or []
                    latest = events[0]["occurred_at"] if events else None
                    tasks = svc.reminders.list_tasks(status="pending")
                    open_tasks = len(tasks)
                    snapshot = (len(events), latest, open_tasks)
                except Exception as exc:  # keep the stream alive on transient DB errors
                    snapshot = ("error", str(exc)[:120], 0)
                if snapshot != last:
                    last = snapshot
                    yield "data: " + JSONResponse({"events": snapshot[0], "latest": snapshot[1],
                                                   "open_tasks": snapshot[2]}).body.decode() + "\n\n"
                else:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(3)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/events")
    def events(limit: int = 50, person_id: str | None = None, day: str | None = None,
               user: dict[str, Any] = Depends(need("view_timeline"))):
        return svc.list_events(limit=min(limit, 200), person_id=person_id, day=day)

    @app.get("/api/events/{event_id}")
    def event_detail(event_id: str, user: dict[str, Any] = Depends(need("view_timeline"))):
        detail = svc.event_detail(event_id)
        if not detail:
            raise HTTPException(status_code=404, detail="event not found")
        return detail

    @app.get("/api/sources")
    def sources(modality: str | None = None, limit: int = 100,
                user: dict[str, Any] = Depends(need("view_timeline"))):
        sql = "SELECT source_id, modality, captured_at, device_id, sha256 FROM captures"
        params: list[Any] = []
        if modality:
            sql += " WHERE modality=?"
            params.append(modality)
        sql += " ORDER BY captured_at DESC LIMIT ?"
        params.append(min(limit, 500))
        rows = []
        for row in svc.store.query(sql, params):
            item = dict(row)
            try:
                item["available"] = svc.gateway.resolve_media(item["source_id"]).is_file()
            except Exception:
                item["available"] = False
            rows.append(item)
        return rows

    @app.delete("/api/sources/{source_id}")
    def delete_source(source_id: str, user: dict[str, Any] = Depends(need("delete_memories"))):
        try:
            return svc.gateway.delete_source(source_id, actor=user["user_id"])
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/note")
    def note(body: AskBody, user: dict[str, Any] = Depends(need("ask_memory"))):
        role = "patient" if user["role"] == "patient" else "family"
        saved = svc.gateway.save_text(text=body.question, role=role,
                                      metadata={"remember_this": True, "user_id": user["user_id"]})
        task = svc.reminders.from_utterance(body.question, event_id=saved["event_id"],
                                            created_by="user", created_by_user=user["user_id"])
        return {"saved": saved, "task": task}

    @app.get("/api/people")
    def people(include_unknown: bool = True, user: dict[str, Any] = Depends(need("view_timeline"))):
        rows = svc.registry.list_people(include_unknown=include_unknown)
        accounts = {r["person_id"]: dict(r) for r in svc.store.query(
            "SELECT user_id, person_id, username, display_name, role, disabled FROM family_users"
            " WHERE person_id IS NOT NULL ORDER BY role, username")}
        for row in rows:
            acct = accounts.get(row["person_id"])
            row["account"] = ({"user_id": acct["user_id"], "username": acct["username"], "role": acct["role"],
                               "display_name": acct["display_name"], "disabled": bool(acct["disabled"])}
                              if acct else None)
        return rows

    @app.get("/api/people/{person_id}")
    def person(person_id: str, user: dict[str, Any] = Depends(need("view_timeline"))):
        try:
            return svc.registry.profile(person_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/people/{person_id}/rename")
    def rename(person_id: str, body: RenameBody, user: dict[str, Any] = Depends(need("name_people"))):
        try:
            person = svc.registry.rename(person_id, body.name, body.relation or None, actor=user["user_id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return person

    @app.post("/api/people/{person_id}/link")
    def link(person_id: str, body: LinkBody, user: dict[str, Any] = Depends(need("name_people"))):
        try:
            return svc.registry.link(person_id, body.module, body.external_id,
                                     external_label=body.external_label, confidence=body.confidence,
                                     status="confirmed" if body.confirmed else "candidate",
                                     actor=user["user_id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # -- photos and faces ------------------------------------------------
    @app.post("/api/photos/classify")
    async def classify_photo(file: UploadFile = File(...),
                             user: dict[str, Any] = Depends(need("view_photos"))):
        """Run the real local face model on one photo. Nothing is stored."""
        if not svc.face.available():
            raise HTTPException(status_code=503,
                                detail="The face model is not installed. Run install.bat again to download it.")
        data = await file.read()
        limit = int(float(svc.cfg.get("media.max_upload_mb", 50))) * 1024 * 1024
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="This photo is too large for the local model.")
        suffix = Path(file.filename or "photo.jpg").suffix.lower() or ".jpg"
        if suffix not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            raise HTTPException(status_code=400, detail="Please choose a JPG or PNG photo.")
        work = Path(tempfile.mkdtemp(prefix="cm_classify_"))
        path = work / f"photo{suffix}"
        path.write_bytes(data)
        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(svc.face.identify, path)
        except Exception as exc:  # the real model failed; say so
            raise HTTPException(status_code=500, detail=f"Face model error: {exc}") from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        faces = [{
            "status": f.get("status"),
            "name": f.get("name"),
            "person_id": f.get("person_id"),
            "score": f.get("match_score"),
            "bbox": f.get("bbox"),
            "quality": f.get("quality"),
        } for f in result.get("faces", [])]
        return {"faces": faces, "count": len(faces),
                "timing_ms": round((time.perf_counter() - started) * 1000),
                "timings": result.get("timings", {}), "errors": result.get("errors", [])}

    @app.get("/api/photos/{source_id}/faces")
    def photo_faces(source_id: str, user: dict[str, Any] = Depends(need("view_photos"))):
        rows = svc.store.query(
            "SELECT s.sighting_id, s.external_id, s.status, s.confidence, s.bbox_json, s.created_at,"
            " s.person_id, p.name AS person_name FROM face_sightings s"
            " LEFT JOIN people p ON p.person_id=s.person_id WHERE s.source_id=? ORDER BY s.created_at",
            (source_id,))
        return [dict(r) for r in rows]

    @app.post("/api/faces/{sighting_id}/assign")
    def assign_face(sighting_id: str, body: FaceAssignBody,
                    user: dict[str, Any] = Depends(need("name_people"))):
        row = svc.store.one("SELECT * FROM face_sightings WHERE sighting_id=?", (sighting_id,))
        if not row:
            raise HTTPException(status_code=404, detail="face sighting not found")
        if not body.person_id:
            raise HTTPException(status_code=400, detail="choose a person")
        person = svc.registry.get(body.person_id)
        if not person:
            raise HTTPException(status_code=404, detail="person not found")
        if row["external_id"]:
            svc.registry.link(body.person_id, "face", row["external_id"],
                              external_label=person.get("name") or "", confidence=1.0,
                              status="confirmed", actor=user["user_id"])
        svc.store.execute("UPDATE face_sightings SET person_id=?, status='identified', confidence=1.0"
                          " WHERE sighting_id=?", (body.person_id, sighting_id))
        if row["event_id"]:
            svc.store.execute(
                "INSERT OR IGNORE INTO event_people(event_id, person_id, status, confidence, source_id)"
                " VALUES (?,?,?,?,?)",
                (row["event_id"], body.person_id, "identified", 1.0, row["source_id"]))
        svc.store.audit("face.assigned", user_id=user["user_id"], object_type="face_sighting",
                        object_id=sighting_id, detail={"person_id": body.person_id})
        person_folders.ensure_person(svc.cfg, svc.store, body.person_id)
        return {"ok": True}

    @app.post("/api/people/{person_id}/face")
    async def enroll_face(person_id: str, file: UploadFile = File(...),
                          user: dict[str, Any] = Depends(need("name_people"))):
        person = svc.registry.get(person_id)
        if not person:
            raise HTTPException(status_code=404, detail="person not found")
        if not svc.face.available():
            raise HTTPException(status_code=503, detail="The face model is not installed.")
        data = await file.read()
        work = Path(tempfile.mkdtemp(prefix="cm_enroll_"))
        path = work / ("photo" + (Path(file.filename or "photo.jpg").suffix.lower() or ".jpg"))
        path.write_bytes(data)
        try:
            result = await asyncio.to_thread(svc.face.enroll, path,
                                             person.get("name") or "Unknown",
                                             person.get("relation") or "")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        external = result.get("person_id")
        if external:
            svc.registry.link(person_id, "face", external,
                              external_label=person.get("name") or "", confidence=1.0,
                              status="confirmed", actor=user["user_id"])
        svc.store.audit("face.enrolled", user_id=user["user_id"], object_type="person",
                        object_id=person_id)
        person_folders.ensure_person(svc.cfg, svc.store, person_id)
        return {"enrolled": True, "external_id": external, "person": person}

    @app.post("/api/links/{link_id}/confirm")
    def confirm_link(link_id: str, user: dict[str, Any] = Depends(need("name_people"))):
        row = svc.store.one("SELECT * FROM identity_links WHERE link_id=?", (link_id,))
        if not row:
            raise HTTPException(status_code=404, detail="link not found")
        return svc.registry.link(row["person_id"], row["module"], row["external_id"],
                                 external_label=row["external_label"], confidence=row["confidence"],
                                 status="confirmed", actor=user["user_id"])

    @app.get("/api/people/{person_id}/folder")
    def person_folder(person_id: str, user: dict[str, Any] = Depends(need("view_timeline"))):
        try:
            manifest = person_folders.ensure_person(svc.cfg, svc.store, person_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return manifest

    @app.post("/api/people/{person_id}/merge/{duplicate_id}")
    def merge(person_id: str, duplicate_id: str, user: dict[str, Any] = Depends(need("name_people"))):
        try:
            return svc.registry.merge(duplicate_id, person_id, actor=user["user_id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # -- tasks -----------------------------------------------------------
    @app.get("/api/tasks")
    def tasks(status: str | None = None, user: dict[str, Any] = Depends(need("view_timeline"))):
        rows = svc.reminders.list_tasks(status=status)
        names = {r["user_id"]: r["display_name"] or r["username"] for r in svc.store.query(
            "SELECT user_id, username, display_name FROM family_users")}
        for row in rows:
            row["created_by_name"] = names.get(row.get("created_by_user")) or row.get("created_by") or ""
        return rows

    @app.post("/api/tasks")
    def create_task(body: TaskBody, user: dict[str, Any] = Depends(need("manage_tasks"))):
        due = None
        if body.due_local:
            try:
                dt = datetime.fromisoformat(body.due_local)
            except ValueError:
                raise HTTPException(status_code=400, detail="due_local must be ISO-8601")
            tz = ZoneInfo(svc.cfg.timezone_name)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            due = {"vague": False, "due_at_local": dt.isoformat(timespec="seconds"),
                   "due_at_utc": dt.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                   "timezone": svc.cfg.timezone_name, "raw": body.due_local}
        return svc.reminders.create_task(title=body.title, due=due, created_by="family",
                                         created_by_user=user["user_id"], source_text=body.title)

    @app.post("/api/tasks/{task_id}/ack")
    def ack(task_id: str, body: AckBody, user: dict[str, Any] = Depends(need("manage_tasks"))):
        return svc.reminders.acknowledge(task_id, body.kind, actor=user["user_id"])

    @app.patch("/api/tasks/{task_id}")
    def edit_task(task_id: str, body: TaskEditBody, user: dict[str, Any] = Depends(need("manage_tasks"))):
        fields: dict[str, Any] = {}
        if body.title:
            fields["title"] = body.title
        if body.notes is not None:
            fields["notes"] = body.notes
        if body.due_local:
            try:
                dt = datetime.fromisoformat(body.due_local)
            except ValueError:
                raise HTTPException(status_code=400, detail="due_local must be ISO-8601")
            tz = ZoneInfo(svc.cfg.timezone_name)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            fields.update({"due_at_local": dt.astimezone(tz).isoformat(timespec="seconds"),
                           "due_at_utc": dt.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                           "timezone": svc.cfg.timezone_name, "status": "pending"})
        return svc.reminders.update(task_id, actor=user["user_id"], **fields)

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str, user: dict[str, Any] = Depends(need("manage_tasks"))):
        return svc.reminders.cancel(task_id, actor=user["user_id"])

    @app.post("/api/tasks/{task_id}/snooze")
    def snooze(task_id: str, body: SnoozeBody, user: dict[str, Any] = Depends(need("manage_tasks"))):
        return svc.reminders.snooze(task_id, body.minutes, actor=user["user_id"])

    # -- assistant -------------------------------------------------------
    @app.post("/api/ask")
    def ask(body: AskBody, user: dict[str, Any] = Depends(need("ask_memory"))):
        answer = svc.assistant.ask(body.question, user_id=user["user_id"])
        return answer | {"contract": "memory.answer.completed/v1"}

    @app.post("/api/ask/voice")
    async def ask_voice(file: UploadFile = File(...), captured_at: str | None = Form(None),
                        user: dict[str, Any] = Depends(need("ask_memory"))):
        when = captured_at or iso(utc_now().astimezone(ZoneInfo(svc.cfg.timezone_name)))
        try:
            return svc.ask_voice(data=await file.read(), filename=file.filename or "question.wav",
                                 captured_at=when)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # -- conversation ----------------------------------------------------
    @app.post("/api/chat")
    def chat(body: ChatBody, user: dict[str, Any] = Depends(need("ask_memory"))):
        try:
            return svc.chat.reply(body.text, session_id=body.session_id, user_id=user["user_id"],
                                  user=user, page=body.page)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/chat/sessions")
    def chat_sessions(user: dict[str, Any] = Depends(need("ask_memory"))):
        return {"sessions": svc.chat.list_sessions(user["user_id"])}

    @app.post("/api/chat/sessions")
    def chat_new_session(user: dict[str, Any] = Depends(need("ask_memory"))):
        return svc.chat.create_session(user["user_id"])

    @app.patch("/api/chat/sessions/{session_id}")
    def chat_rename(session_id: str, body: RenameChatBody, user: dict[str, Any] = Depends(need("ask_memory"))):
        row = svc.store.one("SELECT user_id FROM chat_sessions WHERE session_id=?", (session_id,))
        if not row:
            raise HTTPException(status_code=404, detail="conversation not found")
        if row["user_id"] not in (None, user["user_id"]):
            raise HTTPException(status_code=403, detail="this conversation belongs to another person")
        return svc.chat.rename(session_id, body.title)

    @app.delete("/api/chat/sessions/{session_id}")
    def chat_delete(session_id: str, user: dict[str, Any] = Depends(need("ask_memory"))):
        row = svc.store.one("SELECT user_id FROM chat_sessions WHERE session_id=?", (session_id,))
        if not row:
            raise HTTPException(status_code=404, detail="conversation not found")
        if row["user_id"] not in (None, user["user_id"]):
            raise HTTPException(status_code=403, detail="this conversation belongs to another person")
        svc.chat.delete(session_id)
        return {"ok": True}

    @app.get("/api/chat/{session_id}")
    def chat_history(session_id: str, user: dict[str, Any] = Depends(need("ask_memory"))):
        return {"session_id": session_id, "messages": svc.chat.history(session_id),
                "session": svc.chat.session(session_id)}

    @app.post("/api/chat/voice")
    async def chat_voice(file: UploadFile = File(...), session_id: str | None = Form(None),
                         user: dict[str, Any] = Depends(need("ask_memory"))):
        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="empty recording")
        suffix = ".webm" if (file.filename or "").endswith("webm") else ".wav"
        tmp = Path(svc.cfg.data_dir) / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        path = tmp / f"voice_{new_id('v')}{suffix}"
        path.write_bytes(data)
        try:
            stt = svc.live_stt.transcribe(path)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=503, detail=f"Speech recognition failed: {exc}")
        finally:
            path.unlink(missing_ok=True)
        transcript = (stt.get("text") or "").strip()
        if not transcript:
            raise HTTPException(status_code=422, detail="No speech was recognised in that recording.")
        result = svc.chat.reply(transcript, session_id=session_id, user_id=user["user_id"], user=user)
        result["transcript"] = transcript
        result["stt_model"] = "faster-whisper"
        return result

    @app.post("/api/chat/{session_id}/clear")
    def chat_clear(session_id: str, user: dict[str, Any] = Depends(need("ask_memory"))):
        svc.chat.clear(session_id)
        return {"ok": True}

    @app.get("/api/notifications")
    def notifications(since: str | None = None, user: dict[str, Any] = Depends(need("view_timeline"))):
        """Reminders delivered recently, for the in-app banner and browser notifications."""
        cutoff = since or iso(utc_now().replace(microsecond=0))[:10]
        rows = svc.store.query(
            "SELECT d.delivery_id, d.task_id, d.delivered_at, d.status, t.title, t.due_at_local, t.all_day"
            " FROM task_deliveries d JOIN tasks t ON t.task_id=d.task_id"
            " WHERE d.delivered_at>=? AND d.status='delivered' ORDER BY d.delivered_at DESC LIMIT 20",
            (cutoff,))
        return {"notifications": [dict(r) for r in rows]}

    @app.get("/api/llm/status")
    def llm_status(user: dict[str, Any] = Depends(need("ask_memory"))):
        client = svc.chat.llm
        return {"available": client.available(), "base_url": client.base_url,
                "model": client.model, "installed": client.models()}

    # -- demo household --------------------------------------------------
    @app.post("/api/demo/reset")
    def demo_reset(user: dict[str, Any] = Depends(need("delete_memories"))):
        """Rebuild the fictional demo household. Only demo_* rows are touched."""
        import importlib.util
        script = REPO_ROOT / "scripts" / "seed_demo.py"
        if not script.exists():
            raise HTTPException(status_code=404, detail="demo seed script not found")
        spec = importlib.util.spec_from_file_location("comem_seed_demo", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.main(reset=True)
        return {"ok": True, "household": "Lakshmi Menon (fictional)", "password": "Demo1234!"}

    # -- media & sharing -------------------------------------------------
    @app.get("/api/media/{source_id}")
    def media(source_id: str, user: dict[str, Any] = Depends(need("view_timeline"))):
        row = svc.store.one("SELECT modality FROM captures WHERE source_id=?", (source_id,))
        if not row:
            raise HTTPException(status_code=404, detail="source not found")
        perm = "view_photos" if row["modality"] == "photo" else "view_audio"
        try:
            svc.family.require(user, perm)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        try:
            path = svc.gateway.resolve_media(source_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="no media")
        if not path.exists():
            raise HTTPException(status_code=404, detail="file missing")
        return FileResponse(path, media_type=mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    @app.post("/api/share")
    def share(body: ShareBody, user: dict[str, Any] = Depends(need("share_media"))):
        return svc.family.create_share(target_type=body.target_type, target_id=body.target_id,
                                       user=user, expires_minutes=min(body.minutes, 7 * 24 * 60))

    @app.get("/api/share/{token}")
    def redeem(token: str):
        try:
            return svc.family.redeem_share(token)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    @app.get("/api/share/{token}/media")
    def share_media(token: str):
        try:
            target = svc.family.redeem_share(token)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        if target["target_type"] != "source":
            raise HTTPException(status_code=400, detail="share is not a media source")
        path = svc.gateway.resolve_media(target["target_id"])
        return FileResponse(path, media_type=mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    # -- family ----------------------------------------------------------
    @app.get("/api/family/messages")
    def messages(session_id: str | None = None, user: dict[str, Any] = Depends(need("view_timeline"))):
        sid = session_id or svc.family.default_session()
        return {"session_id": sid, "messages": svc.family.list_messages(sid)}

    @app.post("/api/family/messages")
    def post_message(body: MessageBody, user: dict[str, Any] = Depends(need("view_timeline"))):
        sid = body.session_id or svc.family.default_session()
        role = "patient" if user["role"] == "patient" else ("caregiver" if user["role"] == "admin" else "family")
        source = svc.gateway.save_text(text=body.text, role=role)
        message = svc.family.post_message(sid, role, body.text, sender_user_id=user["user_id"],
                                          source_id=source["source_id"])
        # An explicit family instruction ("remind me to ...") becomes a task immediately.
        task = svc.reminders.from_utterance(body.text, event_id=source.get("event_id"),
                                            created_by="family", created_by_user=user["user_id"])
        return message | {"task": task}

    @app.get("/api/users")
    def users(user: dict[str, Any] = Depends(need("manage_users"))):
        return svc.family.list_users()

    @app.post("/api/users")
    def create_user(body: UserBody, user: dict[str, Any] = Depends(need("manage_users"))):
        try:
            return svc.family.create_user(body.username, body.password, body.role,
                                          display_name=body.display_name, actor=user["user_id"])
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/users/{user_id}/revoke")
    def revoke_user_access(user_id: str, user: dict[str, Any] = Depends(need("manage_users"))):
        target = svc.family.get_user(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="account not found")
        if target["role"] == "admin":
            raise HTTPException(status_code=400, detail="the owner account cannot be revoked here")
        svc.family.set_disabled(user_id, True, actor=user["user_id"])
        return {"ok": True, "disabled": True, "sessions_revoked": True}

    # -- invitation links ------------------------------------------------
    @app.get("/api/invites")
    def invite_list(user: dict[str, Any] = Depends(need("manage_users"))):
        return svc.family.list_invites()

    @app.post("/api/invites")
    def invite_create(body: InviteBody, user: dict[str, Any] = Depends(need("manage_users"))):
        try:
            return svc.family.create_invite(label=body.label, role=body.role,
                                            person_id=body.person_id, days=body.days,
                                            actor=user["user_id"])
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/invites/{invite_id}/revoke")
    def invite_revoke(invite_id: str, user: dict[str, Any] = Depends(need("manage_users"))):
        try:
            return svc.family.revoke_invite(invite_id, actor=user["user_id"])
        except AuthError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/invites/{invite_id}/regenerate")
    def invite_regenerate(invite_id: str, user: dict[str, Any] = Depends(need("manage_users"))):
        try:
            return svc.family.regenerate_invite(invite_id, actor=user["user_id"])
        except AuthError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/invites/{token}/check")
    def invite_check(token: str):
        try:
            invite = svc.family.check_invite(token)
        except AuthError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {k: invite[k] for k in ("label", "role", "person_id", "expires_at", "status")}

    @app.post("/api/invites/{token}/accept")
    def invite_accept(token: str, body: AcceptInviteBody, request: Request, response: Response):
        try:
            user = svc.family.redeem_invite(token, body.username, body.password,
                                            display_name=body.display_name)
            result = svc.family.login(user["username"], body.password)
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        hours = int(float(svc.cfg.get("server.session_hours", 12)))
        secure_cookie(request, response, result["token"], hours)
        return result | {"user": user}

    # -- diagnostics -----------------------------------------------------
    @app.get("/api/jobs")
    def job_list(user: dict[str, Any] = Depends(need("view_timeline"))):
        rows = svc.store.query("SELECT job_id, job_type, priority, status, attempts, error, created_at,"
                               " started_at, finished_at, run_after FROM jobs ORDER BY created_at DESC LIMIT 100")
        return {"stats": jobs.stats(svc.store), "jobs": [dict(r) for r in rows],
                "background_paused": jobs.LIVE.active, "processing": nightly.status(svc.cfg, svc.store)}

    @app.get("/api/processing")
    def processing(user: dict[str, Any] = Depends(need("view_timeline"))):
        return nightly.status(svc.cfg, svc.store)

    @app.patch("/api/processing")
    def processing_update(body: ProcessingBody, user: dict[str, Any] = Depends(need("change_privacy"))):
        result = nightly.save_settings(svc.cfg, svc.store, enabled=body.enabled,
                                       start=body.start, end=body.end)
        svc.store.audit("processing.updated", user_id=user["user_id"],
                        detail={"enabled": result["enabled"], "start": result["start"], "end": result["end"]})
        return result

    @app.get("/api/voice/review")
    def voice_review_list(limit: int = 8, user: dict[str, Any] = Depends(need("view_timeline"))):
        return voice_review.review(svc.store, limit=max(1, min(limit, 50)))

    @app.post("/api/voice/review/{source_id}/label")
    def voice_review_label(source_id: str, body: SpeakerLabelBody,
                           user: dict[str, Any] = Depends(need("name_people"))):
        try:
            return voice_review.correct(svc.store, svc.voice, source_id=source_id,
                                        speaker_key=body.speaker_key, person_id=body.person_id,
                                        name=body.name, relation=body.relation,
                                        actor=user["user_id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/jobs/{job_id}/retry")
    def job_retry(job_id: str, user: dict[str, Any] = Depends(need("change_privacy"))):
        jobs.retry(svc.store, job_id)
        return {"ok": True}

    @app.get("/api/notifications")
    def notifications(user: dict[str, Any] = Depends(need("view_timeline"))):
        rows = svc.store.query(
            "SELECT d.*, t.title FROM task_deliveries d JOIN tasks t ON t.task_id=d.task_id"
            " ORDER BY d.delivered_at DESC LIMIT 30")
        return [dict(r) for r in rows]

    @app.get("/api/models")
    def models(user: dict[str, Any] = Depends(need("view_timeline"))):
        return svc.models_status()

    @app.get("/api/audit")
    def audit(user: dict[str, Any] = Depends(need("change_privacy"))):
        return svc.export_audit()

    # -- UI --------------------------------------------------------------
    if STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    def page(name: str) -> HTMLResponse:
        path = STATIC / name
        if not path.exists():
            raise HTTPException(status_code=404, detail="UI not built")
        return HTMLResponse(path.read_text(encoding="utf-8"))

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page("index.html")

    @app.get("/patient", response_class=HTMLResponse)
    def patient():
        return page("patient.html")

    @app.get("/family", response_class=HTMLResponse)
    def family_page():
        return page("family.html")

    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        return page("login.html")

    return app


