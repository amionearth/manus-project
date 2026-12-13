from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from seed_data.generate import build_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a local SQLite demo database from the bundled synthetic seed records.")
    parser.add_argument("--config", type=Path, default=ROOT / "config.yaml")
    parser.add_argument("--force", action="store_true", help="replace the configured database; otherwise preserve it")
    args = parser.parse_args()
    config_path = args.config.resolve()
    settings = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    configured_db = Path(settings.get("app", {}).get("database_path", "./data/memory_core.sqlite3"))
    destination = configured_db if configured_db.is_absolute() else (ROOT / configured_db).resolve()

    if destination.exists() and not args.force:
        print(f"Keeping existing database: {destination}")
        return 0

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="memory-core-demo-seed-") as temp:
        core, _ = build_database(config_path, Path(temp) / "seed")
        try:
            core.runner.enabled = True
            core.runner.timeout = max(core.runner.timeout, 120.0)
            core.config.setdefault("runtime", {})["enable_extraction"] = False
            if not core.runner.embedding_available():
                raise RuntimeError("Local embedding server is not ready at the configured loopback endpoint.")
            core.rebuild_indexes()
            vector_rows = [dict(row) for row in core.conn.execute(
                "SELECT model_key,dimensions,count(*) AS rows FROM vectors GROUP BY model_key,dimensions ORDER BY model_key"
            )]
            with sqlite3.connect(destination) as target:
                core.conn.backup(target)
        finally:
            core.close()

    print(f"Created synthetic demo database: {destination}")
    print(f"Indexed events with vectors: {vector_rows}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
