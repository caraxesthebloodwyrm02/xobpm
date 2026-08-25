"""Tests for xobpm.spatial — 2D grid validation with ANSI colour logic."""

from __future__ import annotations

import numpy as np
import pytest

from xobpm.spatial import (
    ScanGrid,
    build_grid,
    color_for_confidence,
    confidence_from_score,
    render_grid,
    scan_parallel,
    validate_grid,
)
from xobpm.synthesis import Candidate, Feature

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_candidates(n: int, base_score: float = 5.0) -> list[Candidate]:
    """Create n dummy candidates with linearly decreasing scores."""
    return [
        Candidate(
            pedal_name=f"pedal_{i}",
            board_name="test",
            features=(Feature(name="safety", value=1.0, source="test"),),
            raw_score=base_score - i * 0.5,
            rank=i,
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# Color logic
# ---------------------------------------------------------------------------


def test_color_for_confidence_green():
    c = color_for_confidence(0.9)
    assert "\033[92m" in c  # green


def test_color_for_confidence_yellow():
    c = color_for_confidence(0.6)
    assert "\033[93m" in c  # yellow


def test_color_for_confidence_red():
    c = color_for_confidence(0.3)
    assert "\033[91m" in c  # red


def test_color_for_confidence_grey():
    c = color_for_confidence(0.1)
    assert "\033[90m" in c  # grey


def test_confidence_from_score_normalisation():
    scores = np.array([1.0, 5.0, 10.0])
    assert confidence_from_score(1.0, scores) == pytest.approx(0.0)
    assert confidence_from_score(10.0, scores) == pytest.approx(1.0)
    assert confidence_from_score(5.5, scores) == pytest.approx(0.5)


def test_confidence_from_score_all_equal():
    scores = np.array([3.0, 3.0, 3.0])
    assert confidence_from_score(3.0, scores) == 0.5


# ---------------------------------------------------------------------------
# Grid construction
# ---------------------------------------------------------------------------


def test_build_grid_dimensions():
    cands = _make_candidates(10)
    grid = build_grid(cands, cols=4)
    assert grid.cols == 4
    assert grid.rows == 3  # ceil(10 / 4)
    assert grid.total_candidates == 10


def test_build_grid_empty():
    grid = build_grid([])
    assert grid.rows == 0
    assert grid.total_candidates == 0


def test_build_grid_single_candidate():
    cands = _make_candidates(1)
    grid = build_grid(cands, cols=8)
    assert grid.rows == 1
    assert grid.cells[0][0] is not None
    assert grid.cells[0][1] is None


def test_build_grid_validated_count():
    cands = _make_candidates(5)
    grid = build_grid(cands, cols=5, min_confidence=0.5)
    assert grid.validated_count >= 0
    assert grid.validated_count <= 5


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def test_render_grid_empty():
    grid = ScanGrid(rows=0, cols=8, cells=[], total_candidates=0)
    rendered = render_grid(grid)
    assert "empty" in rendered.lower()


def test_render_grid_ansi():
    cands = _make_candidates(4)
    grid = build_grid(cands, cols=4)
    rendered = render_grid(grid, ansi=True)
    assert "pedal_0" in rendered
    assert "\033[" in rendered  # has ANSI codes


def test_render_grid_plain():
    cands = _make_candidates(4)
    grid = build_grid(cands, cols=4)
    rendered = render_grid(grid, ansi=False)
    assert "pedal_0" in rendered
    assert "\033[" not in rendered  # no ANSI codes


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validate_grid_filters():
    cands = _make_candidates(6)
    grid = build_grid(cands, cols=6)
    valid_cells = validate_grid(grid, min_confidence=0.5)
    for cell in valid_cells:
        assert cell.confidence >= 0.5


# ---------------------------------------------------------------------------
# Parallel scanning
# ---------------------------------------------------------------------------


def test_scan_parallel_completes():
    cands = _make_candidates(8)
    grid = scan_parallel(cands, cols=4, timeout_ms=5000.0)
    assert grid.total_candidates == 8
    assert grid.scan_time_ms >= 0


def test_scan_parallel_empty():
    grid = scan_parallel([], cols=4)
    assert grid.rows == 0
    assert grid.total_candidates == 0


def test_scan_parallel_worker_count():
    """Verify scan_parallel doesn't crash with various worker counts."""
    cands = _make_candidates(4)
    grid = scan_parallel(cands, cols=2, workers=1, timeout_ms=5000.0)
    assert grid.total_candidates == 4
    assert grid.rows == 2
