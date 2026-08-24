"""Spatial scanner: 2D grid validation with ANSI color logic.

Renders scored candidates onto a spatial grid where position encodes rank and
colour encodes confidence. The grid is both a human-readable terminal display
and a programmatic validation surface — cells below a confidence threshold are
marked invalid and excluded from downstream selection.

Parallel scanning uses ``concurrent.futures.ThreadPoolExecutor`` (stdlib) so
the validation of many candidates proceeds concurrently without external deps.
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from .synthesis import Candidate

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# ANSI colour codes
# --------------------------------------------------------------------------

_GREEN: Final[str] = "\033[92m"
_YELLOW: Final[str] = "\033[93m"
_RED: Final[str] = "\033[91m"
_GREY: Final[str] = "\033[90m"
_RESET: Final[str] = "\033[0m"
_BOLD: Final[str] = "\033[1m"

# Confidence band thresholds
_HIGH: Final[float] = 0.8
_MEDIUM: Final[float] = 0.5
_LOW: Final[float] = 0.2


# --------------------------------------------------------------------------
# Dataclasses
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cell:
    """One cell in the spatial scan grid."""

    row: int
    col: int
    candidate: Candidate
    color: str  # ANSI color code
    confidence: float  # 0.0 – 1.0, derived from normalised score
    validated: bool  # passes all gate checks

    def to_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "col": self.col,
            "pedal": self.candidate.pedal_name,
            "confidence": round(self.confidence, 4),
            "validated": self.validated,
            "rank": self.candidate.rank,
        }


@dataclass
class ScanGrid:
    """2D spatial representation of candidate validation."""

    rows: int
    cols: int
    cells: list[list[Cell | None]]
    scan_time_ms: float = 0.0
    total_candidates: int = 0
    validated_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "cols": self.cols,
            "scan_time_ms": round(self.scan_time_ms, 2),
            "total_candidates": self.total_candidates,
            "validated_count": self.validated_count,
        }


# --------------------------------------------------------------------------
# Color logic
# --------------------------------------------------------------------------


def color_for_confidence(confidence: float) -> str:
    """Map a confidence value to its ANSI colour code.

    Band thresholds:
        >= 0.8  green   (high confidence — safe to select)
        >= 0.5  yellow  (medium — review recommended)
        >= 0.2  red     (low — likely rejected)
        <  0.2  grey    (disqualified — below threshold)
    """
    if confidence >= _HIGH:
        return _GREEN
    if confidence >= _MEDIUM:
        return _YELLOW
    if confidence >= _LOW:
        return _RED
    return _GREY


def confidence_from_score(raw_score: float, scores: np.ndarray) -> float:
    """Normalise a raw score to [0, 1] relative to the score range.

    Uses min-max normalisation. If all scores are equal, returns 0.5.
    """
    score_min = float(np.min(scores))
    score_max = float(np.max(scores))
    span = score_max - score_min
    if span == 0:
        return 0.5
    return (raw_score - score_min) / span


# --------------------------------------------------------------------------
# Grid construction
# --------------------------------------------------------------------------


def build_grid(
    candidates: list[Candidate],
    *,
    cols: int = 8,
    min_confidence: float = 0.2,
) -> ScanGrid:
    """Lay candidates into a 2D grid in row-major order.

    Candidates are placed in rank order (best first, left to right, top to
    bottom). Each cell receives a confidence derived from min-max normalisation
    of the raw scores, and a colour from the confidence band.
    """
    if not candidates:
        return ScanGrid(rows=0, cols=cols, cells=[], total_candidates=0)

    scores = np.array([c.raw_score for c in candidates], dtype=np.float64)
    rows_needed = (len(candidates) + cols - 1) // cols

    grid: list[list[Cell | None]] = [[None] * cols for _ in range(rows_needed)]
    validated_count = 0

    for idx, cand in enumerate(candidates):
        r, c = divmod(idx, cols)
        conf = confidence_from_score(cand.raw_score, scores)
        is_valid = conf >= min_confidence
        if is_valid:
            validated_count += 1
        grid[r][c] = Cell(
            row=r,
            col=c,
            candidate=cand,
            color=color_for_confidence(conf),
            confidence=conf,
            validated=is_valid,
        )

    return ScanGrid(
        rows=rows_needed,
        cols=cols,
        cells=grid,
        total_candidates=len(candidates),
        validated_count=validated_count,
    )


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def render_grid(grid: ScanGrid, *, ansi: bool = True) -> str:
    """Render the grid as a terminal-friendly string.

    Each cell shows the pedal name (truncated to 12 chars) coloured by
    confidence. With ``ansi=False``, plain text is returned.
    """
    if not grid.cells:
        return "(empty grid)"

    lines: list[str] = []
    max_name_len = 12
    separator = "+" + ("-" * (max_name_len + 2) + "+") * grid.cols

    lines.append(separator)
    for row in grid.cells:
        parts: list[str] = []
        for cell in row:
            if cell is None:
                parts.append(" " * (max_name_len + 2))
            else:
                name = cell.candidate.pedal_name[:max_name_len].ljust(max_name_len)
                if ansi:
                    parts.append(f" {cell.color}{name}{_RESET} ")
                else:
                    parts.append(f" {name} [{_band_label(cell.confidence)}] ")
        lines.append("|" + "|".join(parts) + "|")
        lines.append(separator)

    # Summary line
    lines.append(
        f"Scanned {grid.total_candidates} candidates, "
        f"{grid.validated_count} validated, "
        f"{grid.scan_time_ms:.1f}ms"
    )
    return "\n".join(lines)


def _band_label(confidence: float) -> str:
    """Human-readable band label for plain-text rendering."""
    if confidence >= _HIGH:
        return "HIGH"
    if confidence >= _MEDIUM:
        return "MED"
    if confidence >= _LOW:
        return "LOW"
    return "---"


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


def validate_grid(
    grid: ScanGrid,
    *,
    min_confidence: float = 0.5,
) -> list[Cell]:
    """Return only cells above the confidence threshold."""
    result: list[Cell] = []
    for row in grid.cells:
        for cell in row:
            if cell is not None and cell.confidence >= min_confidence:
                result.append(cell)
    return result


# --------------------------------------------------------------------------
# Parallel scanning
# --------------------------------------------------------------------------


def _validate_one(
    candidate: Candidate,
    row: int,
    col: int,
    scores: np.ndarray,
    min_confidence: float,
) -> Cell:
    """Validate a single candidate — run in a thread."""
    conf = confidence_from_score(candidate.raw_score, scores)
    return Cell(
        row=row,
        col=col,
        candidate=candidate,
        color=color_for_confidence(conf),
        confidence=conf,
        validated=conf >= min_confidence,
    )


def scan_parallel(
    candidates: list[Candidate],
    *,
    cols: int = 8,
    workers: int | None = None,
    min_confidence: float = 0.5,
    timeout_ms: float = 100.0,
) -> ScanGrid:
    """Validate candidates in parallel using ThreadPoolExecutor.

    Workers defaults to ``min(4, os.cpu_count())`` — most portable pattern.
    The ``timeout_ms`` parameter bounds total wall-clock time; unfinished
    cells are marked as not validated.
    """
    if not candidates:
        return ScanGrid(rows=0, cols=cols, cells=[], total_candidates=0)

    # Bound unbounded input — chunk to avoid queuing 1000s of futures at once
    max_candidates = 2000
    if len(candidates) > max_candidates:
        logger.warning("scan_parallel: truncating %d candidates to %d", len(candidates), max_candidates)
        candidates = candidates[:max_candidates]

    effective_workers = workers or min(4, os.cpu_count() or 4)
    scores = np.array([c.raw_score for c in candidates], dtype=np.float64)
    rows_needed = (len(candidates) + cols - 1) // cols
    grid: list[list[Cell | None]] = [[None] * cols for _ in range(rows_needed)]
    validated_count = 0

    t0 = time.monotonic()
    timeout_s = timeout_ms / 1000.0

    with ThreadPoolExecutor(max_workers=effective_workers) as pool:
        futures = {}
        for idx, cand in enumerate(candidates):
            r, c = divmod(idx, cols)
            fut = pool.submit(_validate_one, cand, r, c, scores, min_confidence)
            futures[fut] = (r, c)

        try:
            for fut in as_completed(futures, timeout=timeout_s):
                try:
                    cell = fut.result(timeout=0.01)
                    grid[cell.row][cell.col] = cell
                    if cell.validated:
                        validated_count += 1
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Spatial validation worker error: %s", exc)
        except TimeoutError:
            # Global budget exceeded — cancel pending futures and continue with validated subset
            for fut in futures:
                fut.cancel()
            logger.debug("scan_parallel: global timeout %.1fms exceeded", timeout_ms)

    elapsed_ms = (time.monotonic() - t0) * 1000.0

    return ScanGrid(
        rows=rows_needed,
        cols=cols,
        cells=grid,
        scan_time_ms=elapsed_ms,
        total_candidates=len(candidates),
        validated_count=validated_count,
    )
