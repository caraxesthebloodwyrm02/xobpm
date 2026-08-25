"""Iterative discipline: pre-validated iterations, post-iteration collection.

An iteration of a resolved batch passes two gates, in order:

* **pre** — validation checks run before any frame executes: every step must
  bind to a live pedal, and every frame must carry an explicit classification
  verdict (allowed, or blocked for a stated reason). A batch that cannot
  explain itself never starts.
* **post** — :func:`gc.collect` runs after execution so each iteration leaves
  no uncollected cycles behind. Long batches stay clean instead of accreting
  garbage proportional to iteration count.

The executor itself is unchanged — :mod:`xobpm.run` still owns the
execute/defer gate and the workspace jail. Discipline wraps it; it never
replaces it.
"""

from __future__ import annotations

import gc
from dataclasses import dataclass, field
from typing import Any

from .board import Board, Frame
from .pedal import PedalError, Rack
from .run import DEFAULT_TIMEOUT, FrameResult, classify, run_frames


class DisciplineError(RuntimeError):
    """Pre-execution validation failed; the iteration was refused."""


def pre_validate(board: Board, rack: Rack, frames: list[Frame]) -> tuple[bool, list[str]]:
    """Validation checks run before an iteration executes anything.

    Returns ``(ok, failures)`` with an empty ``failures`` list meaning clean:

    * every step in the board binds to its pedal (unknown pedals and arity
      errors surface here, not mid-run);
    * every frame resolves to an explicit classification — allowed, or blocked
      with a stated reason. A frame that is blocked *without* a reason means
      the gate itself has drifted, and that is refused.
    """
    failures: list[str] = []
    for step in board.steps:
        try:
            rack.get(step.pedal).bind(step)
        except PedalError as exc:
            failures.append(f"bind {step.pedal}: {exc}")
    if failures:
        return False, failures

    for frame in frames:
        try:
            allowed, reason = classify(board, rack, frame)
        except PedalError as exc:
            failures.append(f"{frame.label()}: unclassifiable ({exc})")
            continue
        if not allowed and not reason:
            failures.append(f"{frame.label()}: blocked without a stated reason")
    return not failures, failures


def post_cleanup() -> dict[str, int]:
    """Collection run after an iteration. Returns what gc reclaimed."""
    collected = gc.collect()
    return {"collected": collected, "garbage": len(gc.garbage)}


@dataclass
class IterationReport:
    """What one disciplined iteration did, end to end."""

    index: int
    board: str
    pre_ok: bool
    pre_failures: list[str] = field(default_factory=list)
    results: list[FrameResult] = field(default_factory=list)
    gc_collected: int = 0

    @property
    def executed(self) -> int:
        return sum(1 for r in self.results if r.status == "executed")

    @property
    def deferred(self) -> int:
        return sum(1 for r in self.results if r.status == "deferred")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "failed")

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "board": self.board,
            "pre_ok": self.pre_ok,
            "pre_failures": self.pre_failures,
            "executed": self.executed,
            "deferred": self.deferred,
            "failed": self.failed,
            "gc_collected": self.gc_collected,
            "results": [r.to_dict() for r in self.results],
        }


def iterate_disciplined(
    index: int,
    board: Board,
    rack: Rack,
    frames: list[Frame],
    *,
    timeout: int = DEFAULT_TIMEOUT,
) -> IterationReport:
    """One gated iteration: validate at pre, execute, collect at post."""
    pre_ok, failures = pre_validate(board, rack, frames)
    report = IterationReport(index=index, board=board.name, pre_ok=pre_ok, pre_failures=failures)
    if not pre_ok:
        return report
    try:
        report.results = run_frames(board, rack, frames, timeout=timeout)
    finally:
        report.gc_collected = post_cleanup()["collected"]
    return report
