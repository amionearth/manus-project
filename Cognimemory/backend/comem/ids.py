"""Stable identifiers and the common source envelope.

IDs are time-sortable: prefix + 13 hex chars of nanoseconds + 8 random hex chars.
They are opaque strings; no display name is ever used as a key.
"""
from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

PREFIXES = {
    "source": "src", "capture": "cap", "event": "evt", "person": "per",
    "object": "obj", "utterance": "utt", "media": "med", "task": "task",
    "reminder": "rem", "message": "msg", "job": "job", "user": "usr",
    "session": "ses", "share": "shr", "link": "lnk", "audit": "aud",
}


def new_id(kind: str) -> str:
    prefix = PREFIXES.get(kind, kind[:3])
    return f"{prefix}_{time.time_ns():013x}{secrets.token_hex(4)}"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """ISO-8601 with an explicit offset, microsecond precision."""
    return dt.isoformat(timespec="microseconds")


def local_now(tz_name: str) -> datetime:
    return datetime.now(ZoneInfo(tz_name))


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        # Never silently treat a naive timestamp as UTC; callers must pass offsets.
        return None
    return dt


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def envelope(
    *,
    source_id: str,
    capture_id: str,
    modality: str,
    captured_at: str,
    received_at: str,
    timezone_name: str,
    device_id: str,
    media_path: str | None,
    sha256: str | None,
    consent_context: str | None = "default-local-consent",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "source_id": source_id,
        "capture_id": capture_id,
        "modality": modality,
        "captured_at": captured_at,
        "received_at": received_at,
        "timezone": timezone_name,
        "device_id": device_id,
        "media_path": media_path,
        "sha256": sha256,
        "consent_context": consent_context,
        "metadata": metadata or {},
    }
