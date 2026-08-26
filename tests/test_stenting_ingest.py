import json

import pytest

from xobpm.data.stenting_ingest import ingest_stenting_record


def test_ingest_stenting_record_valid(tmp_path, monkeypatch):
    test_ledger = tmp_path / "test_ledger.jsonl"
    test_log = tmp_path / "logs" / "test_ingest.log"
    monkeypatch.setattr("xobpm.data.stenting_ingest.LEDGER_PATH", test_ledger)
    monkeypatch.setattr("xobpm.data.stenting_ingest.LOG_PATH", test_log)

    record = {
        "process_name": "STENTING",
        "process_id": "TEST_001",
        "numeric_ids": [100, 200],
        "duration_s": 1.5,
        "flags": ["TEST"],
        "settings": {"cm": 10, "kV": 50, "mA": 100, "D": 20, "RAQ": 5, "CAUD": 5},
        "scope": "test",
    }

    ingest_stenting_record(record)
    assert test_ledger.exists()
    lines = test_ledger.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["process_name"] == "STENTING"
    assert "timestamp" in data

def test_ingest_stenting_record_invalid(tmp_path, monkeypatch):
    test_ledger = tmp_path / "test_ledger.jsonl"
    monkeypatch.setattr("xobpm.data.stenting_ingest.LEDGER_PATH", test_ledger)

    invalid_record = {
        "process_name": "STENTING",
        # missing process_id
    }

    with pytest.raises(ValueError, match="Record validation failed"):
        ingest_stenting_record(invalid_record)
