import sqlite3
from pathlib import Path

db = Path(__file__).resolve().parent.parent / "data" / "comem.db"
con = sqlite3.connect(db)
tables = [r[0] for r in con.execute(
    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
print("tables:", len(tables))
for t in tables:
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
    n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"- {t} ({len(cols)} cols, {n} rows): {', '.join(cols)}")
print("schema version:", con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])
