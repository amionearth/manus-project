# Migrations

COMEM stores its full schema in `comem/db.py::SCHEMA` and applies it idempotently
(`CREATE TABLE IF NOT EXISTS`) on every startup. Schema changes are versioned in the
`schema_migrations` table; the current version is **1**.

## Adding a migration

1. Back up first: `python -m comem backup` (copies `data/comem.db`; copy `data/media`
   separately if you also change media layout).
2. Add the new statements to `comem/db.py::migrate()`, guarded by the next version number:

```python
version = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
if version < 2:
    self.conn.execute("ALTER TABLE tasks ADD COLUMN remind_before_minutes INTEGER DEFAULT 0")
    self.conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (2, ?)",
                      (iso(utc_now()),))
```

3. Bump `__version__` in `comem/__init__.py` and add a `CHANGELOG.md` entry.
4. Run `python -m pytest -q` (the fixtures create a fresh database, so both fresh-install
   and upgrade paths should be exercised manually at least once on a copy of a real DB).

## Restoring a backup

Stop COMEM, replace `data/comem.db` (and remove `-wal`/`-shm` files) with the backup, then
start again. Migrations run automatically. Media files are not part of the DB backup.
