"""Iterative discipline: validation at pre, gc() at post, evidence throughout."""

from __future__ import annotations

import gc
from pathlib import Path

from xobpm.board import Board
from xobpm.db import DisciplineDB, IterationRecord
from xobpm.discipline import iterate_disciplined, post_cleanup, pre_validate


def test_clean_board_passes_pre_validation(rack) -> None:
    board = Board.from_chain("b", "eq:master=64/scale:factor=1.5")
    ok, failures = pre_validate(board, rack, board.resolve(rack))
    assert ok is True
    assert failures == []


def test_unknown_pedal_is_caught_at_pre_not_mid_run(rack) -> None:
    # The bind check fires before any frame is examined, so an unresolvable
    # board is refused at pre with a named pedal rather than mid-run.
    from xobpm.chain import parse_chain

    board = Board(name="b", steps=tuple(parse_chain("eq:master=1/chorus")))
    ok, failures = pre_validate(board, rack, [])
    assert ok is False
    assert any("chorus" in f for f in failures)


def test_blocked_frames_carry_reasons_through_pre(rack) -> None:
    board = Board.from_chain("b", "germinate")
    ok, failures = pre_validate(board, rack, board.resolve(rack))
    # Mutating is a *stated* reason — discipline passes it through to the executor.
    assert ok is True
    assert failures == []


def test_post_cleanup_collects_and_reports() -> None:
    cycle = []
    cycle.append(cycle)  # unreachable cycle for gc to reclaim
    del cycle
    stats = post_cleanup()
    assert set(stats) == {"collected", "garbage"}
    assert all(isinstance(v, int) for v in stats.values())
    assert len(gc.garbage) == 0


def test_iteration_executes_and_collects(rack) -> None:
    board = Board.from_chain("b", "eq:master=0|127")
    report = iterate_disciplined(0, board, rack, board.resolve(rack))
    assert report.pre_ok is True
    assert report.executed == 2
    assert report.deferred == 0
    assert report.gc_collected >= 0


def test_mutating_batch_defers_whole_and_still_collects(rack) -> None:
    board = Board.from_chain("b", "eq:master=64/germinate")
    report = iterate_disciplined(0, board, rack, board.resolve(rack))
    assert report.executed == 0
    assert report.deferred == 1
    assert report.results[0].actions == []  # invariant: deferred runs nothing


def test_failed_pre_skips_execution_entirely(rack) -> None:
    from xobpm.chain import parse_chain

    board = Board(name="b", steps=tuple(parse_chain("eq:master=1/nope")))
    frames = [{"index": 0}]  # placeholder; pre fails before frames are touched
    report = iterate_disciplined(3, board, rack, frames)  # type: ignore[arg-type]
    assert report.index == 3
    assert report.pre_ok is False
    assert report.results == []
    assert report.gc_collected == 0  # nothing ran, nothing to collect


def test_disciplined_run_leaves_sqlite_evidence(tmp_path: Path, rack) -> None:
    db_path = tmp_path / "evidence.db"
    board = Board.from_chain("b", "eq:master=0|127")
    frames = board.resolve(rack)
    report = iterate_disciplined(0, board, rack, frames)

    with DisciplineDB(db_path) as db:
        db.record(
            IterationRecord(
                board=report.board,
                frames=len(frames),
                executed=report.executed,
                deferred=report.deferred,
                failed=report.failed,
                pre_ok=report.pre_ok,
                gc_collected=report.gc_collected,
            )
        )
        rows = db.recent()
    assert len(rows) == 1
    assert rows[0].record.board == "b"
    assert rows[0].record.executed == 2
