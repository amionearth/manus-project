import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jsonschema import validate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "seed_data" / "fixtures"
SCHEMAS = {
    "text": "text_message.schema.json",
    "voice": "voice_labeler.schema.json",
    "photo": "photo_understanding.schema.json",
}
ANCHOR = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def test_bundled_seed_payloads_match_contracts_and_window() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest) == 40
    timestamps = []

    for item in manifest:
        payload = json.loads((FIXTURES / item["file"]).read_text(encoding="utf-8"))
        schema = json.loads((ROOT / "contracts" / SCHEMAS[item["kind"]]).read_text(encoding="utf-8"))
        validate(payload, schema)
        assert payload["source_id"] == item["source_id"]
        timestamp = payload.get("time") or payload.get("captured_at")
        timestamps.append(datetime.fromisoformat(timestamp))

    assert all(ANCHOR - timedelta(days=60) <= timestamp <= ANCHOR for timestamp in timestamps)
