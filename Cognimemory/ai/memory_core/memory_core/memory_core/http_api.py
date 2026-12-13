from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .core import MemoryCore


class QueryBody(BaseModel):
    text: str
    now: str | None = None


class BackgroundBody(BaseModel):
    budget_seconds: float = 2.0


class IdBody(BaseModel):
    id: str


def create_app(config_path: str | Path = "config.yaml") -> FastAPI:
    core = MemoryCore(config_path)
    app = FastAPI(title="memory_core", version="0.1.0", docs_url=None, redoc_url=None)
    app.state.memory_core = core

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "sqlite": str(core.db_path), "queued_jobs": core.conn.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0]}

    def ingest(kind: str, payload: dict[str, Any]):
        try:
            return {"source_id": getattr(core, f"ingest_{kind}")(payload)}
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/ingest/voice")
    def ingest_voice(payload: dict[str, Any]): return ingest("voice", payload)

    @app.post("/ingest/face")
    def ingest_face(payload: dict[str, Any]): return ingest("face", payload)

    @app.post("/ingest/photo")
    def ingest_photo(payload: dict[str, Any]): return ingest("photo", payload)

    @app.post("/ingest/audio_class")
    def ingest_audio_class(payload: dict[str, Any]): return ingest("audio_class", payload)

    @app.post("/ingest/text")
    def ingest_text(payload: dict[str, Any]): return ingest("text", payload)

    @app.post("/query")
    def query(body: QueryBody): return core.query(body.text, body.now)

    @app.get("/events/{event_id}")
    def get_event(event_id: str):
        result = core.get_event(event_id)
        if result is None: raise HTTPException(status_code=404, detail="event not found")
        return result

    @app.get("/daily-summary/{day}")
    def daily_summary(day: str): return core.daily_summary(day)

    @app.post("/background/run")
    def run_background(body: BackgroundBody): return core.run_background(body.budget_seconds)

    @app.post("/background/cancel")
    def cancel_background(): return core.cancel_background()

    @app.delete("/people/{person_id}")
    def delete_person(person_id: str): return core.delete_person(person_id)

    @app.delete("/sources/{source_id}")
    def delete_source(source_id: str): return core.delete_source(source_id)

    @app.post("/indexes/rebuild")
    def rebuild_indexes(): return core.rebuild_indexes()

    @app.get("/export")
    def export_everything(): return core.export_everything()

    return app
