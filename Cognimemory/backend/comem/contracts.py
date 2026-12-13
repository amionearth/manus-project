"""Versioned JSON contracts shared by every COMEM module boundary."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
_cache: dict[str, Draft202012Validator] = {}


class ContractError(ValueError):
    pass


def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / f"{name}.schema.json"
    if not path.exists():
        raise ContractError(f"unknown contract: {name}")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def validate(payload: dict[str, Any], name: str) -> dict[str, Any]:
    if name not in _cache:
        _cache[name] = Draft202012Validator(load_schema(name))
    errors = sorted(_cache[name].iter_errors(payload), key=lambda e: list(e.path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.path) or "<root>"
        raise ContractError(f"{name}: {where}: {first.message}")
    return payload
