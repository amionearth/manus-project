"""Public HTTPS URL / Cloudflare tunnel status (no secrets are exposed)."""
from __future__ import annotations
import json
import ipaddress
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from .config import Config


def _valid_public_url(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().rstrip("/")
    try:
        u = urlparse(value)
        if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.path not in ("", "/") or u.query or u.fragment):
            return None
        host = u.hostname.rstrip(".").lower()
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            if host == "localhost" or host.endswith((".localhost", ".local", ".internal")) or "." not in host:
                return None
        return value
    except Exception:
        return None


def status(cfg: Config) -> dict[str, Any]:
    configured = _valid_public_url(os.environ.get("PUBLIC_BASE_URL"))
    tunnel_name = os.environ.get("CLOUDFLARE_TUNNEL_NAME", "").strip()
    status_file = Path(cfg.data_dir) / "tunnel-status.json"
    tunnel: dict[str, Any] = {"state": "offline", "mode": "none", "public_url": None,
                              "checked_at": None, "detail": "Tunnel is not running."}
    try:
        obj = json.loads(status_file.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            tunnel.update(obj)
    except (OSError, ValueError):
        pass
    discovered = _valid_public_url(tunnel.get("public_url"))
    configured_quick = bool(configured and urlparse(configured).hostname and
                             urlparse(configured).hostname.endswith(".trycloudflare.com"))
    valid_named = bool(configured and tunnel_name)
    base = (configured if valid_named or configured_quick else None) or discovered
    if configured and valid_named:
        tunnel["mode"] = "named"
        if tunnel.get("state") != "connected":
            tunnel["state"] = "configured"
    elif configured and not configured_quick and not tunnel_name:
        tunnel["state"] = "misconfigured"
        tunnel["detail"] = "Set CLOUDFLARE_TUNNEL_NAME to the authenticated named tunnel; refusing to publish an unbound hostname."
    elif discovered:
        base = discovered
    tunnel["public_url"] = base
    return {"state": tunnel.get("state", "offline"), "mode": tunnel.get("mode", "none"),
            "public_url": base, "checked_at": tunnel.get("checked_at"),
            "detail": tunnel.get("detail", ""), "permanent": bool(valid_named)}
