"""Overnight photo/audio processing window (default 02:00-05:00, configurable)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import Config
from .db import Store
from .ids import iso, utc_now

SETTING_ENABLED = "processing.nightly.enabled"
SETTING_START = "processing.nightly.start"
SETTING_END = "processing.nightly.end"


def _hhmm(value: str, fallback: str) -> str:
    try:
        hh, mm = value.strip().split(":")
        h, m = int(hh), int(mm)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}"
    except Exception:
        pass
    return fallback


def settings(cfg: Config, store: Store) -> dict[str, Any]:
    default_enabled = bool(cfg.get("processing.nightly.enabled", False))
    default_start = str(cfg.get("processing.nightly.start", "02:00"))
    default_end = str(cfg.get("processing.nightly.end", "05:00"))
    raw_enabled = store.setting(SETTING_ENABLED)
    enabled = default_enabled if raw_enabled is None else raw_enabled == "1"
    start = _hhmm(store.setting(SETTING_START) or default_start, "02:00")
    end = _hhmm(store.setting(SETTING_END) or default_end, "05:00")
    return {
        "enabled": enabled,
        "start": start,
        "end": end,
        "timezone": str(cfg.get("app.timezone", "Asia/Kolkata")),
        "max_per_night": int(cfg.get("processing.nightly.max_per_night", 300)),
    }


def save_settings(cfg: Config, store: Store, *, enabled: bool | None = None,
                  start: str | None = None, end: str | None = None) -> dict[str, Any]:
    if enabled is not None:
        store.set_setting(SETTING_ENABLED, "1" if enabled else "0")
    if start is not None:
        store.set_setting(SETTING_START, _hhmm(start, "02:00"))
    if end is not None:
        store.set_setting(SETTING_END, _hhmm(end, "05:00"))
    return settings(cfg, store)


def _now_local(cfg: Config) -> datetime:
    tz = ZoneInfo(str(cfg.get("app.timezone", "Asia/Kolkata")))
    return datetime.now(tz)


def _minutes(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def in_window(cfg: Config, store: Store, now: datetime | None = None) -> bool:
    s = settings(cfg, store)
    current = (now or _now_local(cfg)).astimezone(ZoneInfo(s["timezone"]))
    minute = current.hour * 60 + current.minute
    start, end = _minutes(s["start"]), _minutes(s["end"])
    if start == end:
        return True
    if start < end:
        return start <= minute < end
    # window crosses midnight, e.g. 23:00-05:00
    return minute >= start or minute < end


def next_window_start(cfg: Config, store: Store, now: datetime | None = None) -> datetime:
    s = settings(cfg, store)
    tz = ZoneInfo(s["timezone"])
    current = (now or _now_local(cfg)).astimezone(tz)
    hour, minute = (int(v) for v in s["start"].split(":"))
    candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(days=1)
    return candidate


def run_after_for_new_media(cfg: Config, store: Store, now: datetime | None = None) -> str | None:
    """ISO timestamp when a newly captured photo/audio may be processed, or None now."""
    s = settings(cfg, store)
    if not s["enabled"] or in_window(cfg, store, now):
        return None
    return iso(next_window_start(cfg, store, now).astimezone(ZoneInfo("UTC")))


def status(cfg: Config, store: Store) -> dict[str, Any]:
    s = settings(cfg, store)
    queued_night = store.one(
        "SELECT COUNT(*) AS n FROM jobs WHERE status='queued' AND run_after IS NOT NULL"
    )["n"]
    waiting_next = store.one(
        "SELECT COUNT(*) AS n FROM jobs WHERE status='queued' AND run_after IS NOT NULL"
        " AND run_after>?", (iso(utc_now()),))["n"]
    return {
        **s,
        "in_window": in_window(cfg, store),
        "next_window": iso(next_window_start(cfg, store).astimezone(ZoneInfo("UTC"))),
        "queued_for_night": queued_night,
        "waiting_for_next_window": waiting_next,
    }
