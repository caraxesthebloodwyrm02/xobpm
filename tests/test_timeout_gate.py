"""Tests for xobpm.timeout_gate — dynamic computation budget enforcement."""

from __future__ import annotations

import json

import pytest

from xobpm.timeout_gate import (
    GateResult,
    TimeoutConfig,
    adapt_budget,
    gate,
    load_timeout_config,
    shed_candidates,
)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def test_default_config():
    cfg = TimeoutConfig()
    assert cfg.max_ms == 100.0
    assert cfg.soft_ms == 50.0
    assert cfg.shed_strategy == "rank"
    assert cfg.adaptive is True


def test_load_config_defaults_when_missing(tmp_path):
    cfg = load_timeout_config(tmp_path / "nonexistent.json")
    assert cfg == TimeoutConfig()


def test_load_config_from_json(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text('{"max_ms": 200.0, "shed_strategy": "fifo"}')
    cfg = load_timeout_config(p)
    assert cfg.max_ms == 200.0
    assert cfg.shed_strategy == "fifo"
    assert cfg.soft_ms == 50.0  # default


def test_load_config_bad_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{{invalid}}")
    cfg = load_timeout_config(p)
    assert cfg == TimeoutConfig()


def test_load_config_rejects_backwards_bool_truthiness(tmp_path):
    """'adaptive': 'false' is Python-truthy, so bare bool() reads it as True.

    Same defect mechanism resolver.py's _validate_and_clamp_knobs closed:
    bool(v) is truthiness, not a validating cast, and "false" is a non-empty
    string.
    """
    p = tmp_path / "cfg.json"
    p.write_text('{"adaptive": "false"}')
    cfg = load_timeout_config(p)
    assert cfg.adaptive is False


def test_load_config_refuses_bool_slip_into_numeric_field(tmp_path):
    """A JSON bool for a float/int field must not silently become 1.0/1.

    float(True) == 1.0 and int(True) == 1 both succeed today, so a malformed
    "max_ms": true is accepted as 1.0ms instead of being refused. A cast that
    rejects bool-into-numeric (as Knob._cast_number already does) must fall
    back to the default instead of silently miscasting.
    """
    p = tmp_path / "cfg.json"
    p.write_text('{"max_ms": true}')
    cfg = load_timeout_config(p)
    assert cfg.max_ms == TimeoutConfig().max_ms


def test_config_to_dict():
    cfg = TimeoutConfig(max_ms=150.0)
    d = cfg.to_dict()
    assert d["max_ms"] == 150.0
    assert "shed_strategy" in d


# ---------------------------------------------------------------------------
# Shedding
# ---------------------------------------------------------------------------


def test_shed_rank():
    items = [1, 2, 3, 4, 5]
    result = shed_candidates(items, 2, "rank")
    assert result == [1, 2, 3]


def test_shed_fifo():
    items = [1, 2, 3, 4, 5]
    result = shed_candidates(items, 2, "fifo")
    assert result == [3, 4, 5]


def test_shed_random_middle_out():
    items = [1, 2, 3, 4, 5]
    result = shed_candidates(items, 2, "random")
    assert len(result) == 3
    # Head and tail preserved
    assert 1 in result
    assert 5 in result


def test_shed_zero():
    items = [1, 2, 3]
    result = shed_candidates(items, 0, "rank")
    assert result == [1, 2, 3]


def test_shed_all():
    items = [1, 2, 3]
    result = shed_candidates(items, 5, "rank")
    assert result == []


def test_shed_empty():
    result = shed_candidates([], 3, "rank")
    assert result == []


def test_shed_unknown_strategy_falls_back():
    items = [1, 2, 3, 4]
    result = shed_candidates(items, 1, "unknown_strategy")
    assert result == [1, 2, 3]  # falls back to rank


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------


def test_gate_basic():
    candidates = list(range(10))
    result = gate(lambda c: sum(c), candidates)
    assert result.candidates_in == 10
    assert result.candidates_out == 10
    assert result.shed_count == 0
    assert result.result == 45
    assert result.elapsed_ms >= 0


def test_gate_with_pre_shed():
    candidates = list(range(10))
    result = gate(lambda c: len(c), candidates, pre_shed=3)
    assert result.candidates_in == 10
    assert result.candidates_out == 7
    assert result.shed_count == 3
    assert result.result == 7


def test_gate_fast_path_flag():
    # Generous on both bounds. soft_ms alone would exceed the default
    # max_ms=100 and is refused: soft > max makes this assertion vacuous.
    cfg = TimeoutConfig(soft_ms=5000.0, max_ms=10000.0)
    candidates = list(range(5))
    result = gate(lambda c: c, candidates, config=cfg)
    assert result.fast_path_hit is True


def test_gate_result_to_dict():
    gr = GateResult(
        candidates_in=10, candidates_out=7, shed_count=3,
        elapsed_ms=42.5, budget_used_pct=42.5, fast_path_hit=True,
        result=None,
    )
    d = gr.to_dict()
    assert d["shed_count"] == 3
    assert "result" not in d  # to_dict excludes result


# ---------------------------------------------------------------------------
# Adaptive budget
# ---------------------------------------------------------------------------


def test_adapt_budget_no_history():
    cfg = TimeoutConfig()
    result = adapt_budget([], cfg)
    assert result.soft_ms == cfg.soft_ms


def test_adapt_budget_disabled():
    cfg = TimeoutConfig(adaptive=False)
    history = [
        GateResult(10, 10, 0, 10.0, 10.0, True),
        GateResult(10, 10, 0, 10.0, 10.0, True),
    ]
    result = adapt_budget(history, cfg)
    assert result.soft_ms == cfg.soft_ms


def test_adapt_budget_tightens_on_fast_runs():
    cfg = TimeoutConfig(soft_ms=50.0)
    # All runs fast (< soft_ms)
    history = [
        GateResult(10, 10, 0, 5.0, 5.0, True)
        for _ in range(10)
    ]
    result = adapt_budget(history, cfg)
    # Should tighten — new soft_ms should be less than original
    assert result.soft_ms < cfg.soft_ms


def test_adapt_budget_relaxes_on_slow_runs():
    cfg = TimeoutConfig(soft_ms=10.0, max_ms=100.0)
    # All runs slow (> soft_ms → fast_path_hit=False)
    history = [
        GateResult(10, 10, 0, 80.0, 80.0, False)
        for _ in range(10)
    ]
    result = adapt_budget(history, cfg)
    # Should relax — new soft_ms should be greater than original
    assert result.soft_ms > cfg.soft_ms


# ---------------------------------------------------------------------------
# soft_ms <= max_ms invariant
# ---------------------------------------------------------------------------


def test_soft_above_max_is_refused():
    """A soft target above the hard ceiling makes fast_path_hit trivially true,
    so it is refused at construction rather than silently accepted."""
    with pytest.raises(ValueError, match="must not exceed max_ms"):
        TimeoutConfig(soft_ms=200.0, max_ms=100.0)


def test_soft_equal_to_max_is_allowed():
    cfg = TimeoutConfig(soft_ms=100.0, max_ms=100.0)
    assert cfg.soft_ms == cfg.max_ms


def test_malformed_config_file_falls_back_to_defaults(tmp_path):
    """soft > max in a config file falls back to defaults with a warning
    rather than producing a gate whose fast path never signals."""
    bad = tmp_path / "timeout.json"
    bad.write_text(json.dumps({"soft_ms": 500.0, "max_ms": 100.0}), encoding="utf-8")
    cfg = load_timeout_config(bad)
    assert cfg.soft_ms <= cfg.max_ms


def test_adapt_budget_never_produces_soft_above_max():
    """The tighten branch multiplies the average by 1.1; when soft_ms is already
    at max_ms every run reads as a fast-path hit, so the result must be clamped
    or it would violate the invariant it feeds back into."""
    cfg = TimeoutConfig(soft_ms=100.0, max_ms=100.0)
    history = [GateResult(10, 10, 0, 100.0, 100.0, True) for _ in range(10)]
    result = adapt_budget(history, cfg)
    assert result.soft_ms <= result.max_ms
