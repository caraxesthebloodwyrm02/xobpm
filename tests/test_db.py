"""The SQL store: records land, read back faithfully, and fail closed."""

from __future__ import annotations

from pathlib import Path

import pytest

from xobpm.db import DatabaseError, DisciplineDB, IterationRecord


def make_record(board: str = "b", **over) -> IterationRecord:
    values = dict(
        board=board, frames=4, executed=2, deferred=2, failed=0, pre_ok=True, gc_collected=7
    )
    values.update(over)
    return IterationRecord(**values)


def test_record_and_read_back(tmp_path: Path) -> None:
    with DisciplineDB(tmp_path / "discipline.db") as db:
        row_id = db.record(make_record())
        assert row_id == 1
        rows = db.recent()
        assert len(rows) == 1
        assert rows[0].id == 1
        assert rows[0].record == make_record()


def test_created_timestamp_is_written(tmp_path: Path) -> None:
    with DisciplineDB(tmp_path / "d.db") as db:
        db.record(make_record())
        created = db.recent()[0].created
        assert "T" in created  # ISO-8601 datetime, not an epoch int


def test_newest_first_ordering(tmp_path: Path) -> None:
    with DisciplineDB(tmp_path / "d.db") as db:
        for i in range(3):
            db.record(make_record(board=f"b{i}"))
        ids = [row.id for row in db.recent()]
        assert ids == [3, 2, 1]


def test_limit_bounds_the_read(tmp_path: Path) -> None:
    with DisciplineDB(tmp_path / "d.db") as db:
        for _ in range(5):
            db.record(make_record())
        assert len(db.recent(limit=2)) == 2


def test_pre_ok_is_a_real_boolean_on_read_back(tmp_path: Path) -> None:
    with DisciplineDB(tmp_path / "d.db") as db:
        db.record(make_record(pre_ok=False))
        assert db.recent()[0].record.pre_ok is False


def test_unopenable_path_fails_closed(tmp_path: Path) -> None:
    missing_dir = tmp_path / "absent" / "nested"
    with pytest.raises(DatabaseError, match="cannot open store"):
        DisciplineDB(missing_dir / "d.db")


def test_corrupt_store_raises_database_error_not_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.db"
    path.write_bytes(b"this is not a database at all")
    with pytest.raises(DatabaseError):
        DisciplineDB(path)


def test_file_is_genuinely_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "real.db"
    with DisciplineDB(path):
        pass
    header = path.read_bytes()[:16]
    assert header.startswith(b"SQLite format 3")
