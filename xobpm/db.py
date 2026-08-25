"""SQLite persistence for disciplined iterations.

A run that claims to be safe should leave evidence behind. This module is the
evidence layer: one small stdlib-only database recording what a disciplined
iteration decided — how many frames ran, how many were deferred, whether the
pre-execution validation passed, and what :func:`gc.collect` reclaimed after.

The layer is deliberately decoupled from the rest of xobpm: it imports nothing
from the package, speaks in plain dataclasses and integers, and fails closed.
Any :mod:`sqlite3` error surfaces as :class:`DatabaseError` rather than leaking
driver exceptions upward — callers should never have to know SQL is involved.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS iterations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created      TEXT NOT NULL,
    board        TEXT NOT NULL,
    frames       INTEGER NOT NULL,
    executed     INTEGER NOT NULL,
    deferred     INTEGER NOT NULL,
    failed       INTEGER NOT NULL,
    pre_ok       INTEGER NOT NULL CHECK (pre_ok IN (0, 1)),
    gc_collected INTEGER NOT NULL
)
"""


class DatabaseError(RuntimeError):
    """The store could not be opened, written, or read."""


@dataclass(frozen=True, slots=True)
class IterationRecord:
    """One row of the ``iterations`` table, minus its assigned id."""

    board: str
    frames: int
    executed: int
    deferred: int
    failed: int
    pre_ok: bool
    gc_collected: int


@dataclass(frozen=True, slots=True)
class IterationRow:
    """A stored iteration, including its id and creation timestamp."""

    id: int
    created: str
    record: IterationRecord


class DisciplineDB:
    """Small append-mostly store over a single SQLite file."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(self._path))
            conn.execute(_SCHEMA)
            conn.commit()
        except sqlite3.Error as exc:
            # connect() may have succeeded before schema setup raised; the
            # connection is ours to close or it leaks (ResourceWarning), since
            # __exit__ never runs for a constructor that did not return.
            if conn is not None:
                conn.close()
            raise DatabaseError(f"cannot open store at {self._path}: {exc}") from exc
        self._conn = conn

    def __enter__(self) -> DisciplineDB:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def record(self, entry: IterationRecord) -> int:
        """Append one iteration; returns its row id."""
        created = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            cursor = self._conn.execute(
                "INSERT INTO iterations"
                " (created, board, frames, executed, deferred, failed, pre_ok,"
                "  gc_collected)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    created,
                    entry.board,
                    entry.frames,
                    entry.executed,
                    entry.deferred,
                    entry.failed,
                    int(entry.pre_ok),
                    entry.gc_collected,
                ),
            )
            self._conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"cannot record iteration for {entry.board!r}: {exc}") from exc
        if cursor.lastrowid is None:
            raise DatabaseError(f"insert for {entry.board!r} returned no row id")
        return int(cursor.lastrowid)

    def recent(self, limit: int = 20) -> list[IterationRow]:
        """Newest iterations first, up to ``limit``."""
        try:
            rows = self._conn.execute(
                "SELECT id, created, board, frames, executed, deferred, failed,"
                " pre_ok, gc_collected"
                " FROM iterations ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"cannot read store at {self._path}: {exc}") from exc
        return [
            IterationRow(
                id=row[0],
                created=row[1],
                record=IterationRecord(
                    board=row[2],
                    frames=row[3],
                    executed=row[4],
                    deferred=row[5],
                    failed=row[6],
                    pre_ok=bool(row[7]),
                    gc_collected=row[8],
                ),
            )
            for row in rows
        ]

    @property
    def path(self) -> Path:
        return self._path
