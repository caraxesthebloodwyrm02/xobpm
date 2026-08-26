import datetime
import json
from pathlib import Path

try:
    from jsonschema import ValidationError, validate
except ImportError:
    validate = None
    ValidationError = Exception

DATA_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = DATA_DIR / "stenting_record_schema.json"
LEDGER_PATH = DATA_DIR / "stenting_ledger.jsonl"
LOG_PATH = DATA_DIR / "logs" / "stenting_ingest.log"

REQUIRED_FIELDS = [
    "process_name",
    "process_id",
    "numeric_ids",
    "duration_s",
    "flags",
    "settings",
    "scope",
]


def _load_schema():
    with SCHEMA_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _append_to_ledger(record: dict):
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _log_operation(record: dict):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "action": "ingest_stenting_record",
        "record": record,
    }
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def ingest_stenting_record(record: dict) -> None:
    schema = _load_schema()
    if validate is not None:
        try:
            validate(instance=record, schema=schema)
        except ValidationError as e:
            raise ValueError(f"Record validation failed: {e.message}") from e
    else:
        for field in REQUIRED_FIELDS:
            if field not in record:
                raise ValueError(
                    f"Record validation failed: missing required field '{field}'"
                )
    record = dict(record)
    record["timestamp"] = datetime.datetime.now(datetime.UTC).isoformat()
    _append_to_ledger(record)
    _log_operation(record)


__all__ = ["ingest_stenting_record"]
