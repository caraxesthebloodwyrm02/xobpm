"""Sweep expansion: counts, determinism, endpoint accuracy, and limits."""

from __future__ import annotations

import pytest

from xobpm.sweep import (
    MAX_POINTS,
    ExpSweep,
    LinearSweep,
    SetSweep,
    SweepError,
    WaveSweep,
    sweep_from_dict,
)


def test_linear_hits_both_endpoints_exactly() -> None:
    values = LinearSweep(lo=0.0, hi=1.0, n=5).values()
    assert values == [0.0, 0.25, 0.5, 0.75, 1.0]
    assert values[0] == 0.0
    assert values[-1] == 1.0


def test_exp_sweep_hits_endpoints_and_follows_curve() -> None:
    values = ExpSweep(lo=10.0, hi=1000.0, n=3).values()
    assert values[0] == 10.0
    assert values[1] == 100.0
    assert values[2] == 1000.0
    assert values == [10.0, 100.0, 1000.0]


def test_exp_sweep_descending_is_allowed() -> None:
    values = ExpSweep(lo=1000.0, hi=10.0, n=3).values()
    assert values == [1000.0, 100.0, 10.0]


def test_exp_sweep_single_point() -> None:
    assert ExpSweep(lo=42.0, hi=100.0, n=1).values() == [42.0]


def test_exp_sweep_refuses_zero_and_mixed_signs() -> None:
    with pytest.raises(SweepError):
        ExpSweep(lo=0.0, hi=100.0, n=5)
    with pytest.raises(SweepError):
        ExpSweep(lo=-10.0, hi=100.0, n=5)
    with pytest.raises(SweepError):
        ExpSweep(lo=10.0, hi=0.0, n=5)


def test_linear_single_point_is_the_low_end() -> None:
    assert LinearSweep(lo=3.0, hi=9.0, n=1).values() == [3.0]


def test_linear_rounding_kills_float_artefacts() -> None:
    # Without rounding this ramp produces 0.30000000000000004, which would make
    # emitted plans differ byte-for-byte across platforms.
    values = LinearSweep(lo=0.0, hi=1.0, n=11).values()
    assert values[3] == 0.3
    assert all(len(repr(v)) < 8 for v in values)


def test_linear_descending_is_allowed() -> None:
    assert LinearSweep(lo=1.0, hi=0.0, n=3).values() == [1.0, 0.5, 0.0]


def test_negative_zero_is_normalised() -> None:
    values = LinearSweep(lo=-1.0, hi=1.0, n=3).values()
    assert values[1] == 0.0
    assert repr(values[1]) == "0.0"


def test_set_preserves_order_and_duplicates() -> None:
    assert SetSweep(items=("b", "a", "b")).values() == ["b", "a", "b"]


def test_wave_returns_toward_its_start() -> None:
    values = WaveSweep(shape="sin", lo=0.0, hi=1.0, n=8).values()
    assert len(values) == 8
    assert values[0] == pytest.approx(0.5, abs=1e-9)
    assert max(values) <= 1.0
    assert min(values) >= 0.0


def test_wave_shapes_differ() -> None:
    kwargs = {"lo": 0.0, "hi": 1.0, "n": 8}
    sin = WaveSweep(shape="sin", **kwargs).values()
    tri = WaveSweep(shape="tri", **kwargs).values()
    saw = WaveSweep(shape="saw", **kwargs).values()
    assert sin != tri != saw
    assert saw == [0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875]


def test_expansion_is_deterministic() -> None:
    sweep = WaveSweep(shape="sin", lo=0.2, hi=0.9, n=13)
    assert sweep.values() == sweep.values()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: LinearSweep(lo=0.0, hi=1.0, n=0),
        lambda: LinearSweep(lo=0.0, hi=1.0, n=MAX_POINTS + 1),
        lambda: SetSweep(items=()),
        lambda: WaveSweep(shape="square", lo=0.0, hi=1.0, n=4),
        lambda: WaveSweep(shape="sin", lo=0.0, hi=1.0, n=0),
    ],
)
def test_invalid_sweeps_are_refused(factory) -> None:
    with pytest.raises(SweepError):
        factory()


def test_dict_round_trip() -> None:
    for sweep in (
        LinearSweep(lo=0.5, hi=2.0, n=4),
        ExpSweep(lo=20.0, hi=20000.0, n=5),
        SetSweep(items=("a", "b")),
        WaveSweep(shape="tri", lo=0.0, hi=1.0, n=6),
    ):
        assert sweep_from_dict(sweep.to_dict()).values() == sweep.values()


def test_unknown_sweep_type_is_refused() -> None:
    with pytest.raises(SweepError):
        sweep_from_dict({"sweep": "spiral"})


def test_render_round_trips_through_the_parser() -> None:
    from xobpm.chain import parse_value

    for sweep in (
        LinearSweep(lo=0.5, hi=2.0, n=4),
        SetSweep(items=("0.1", "0.5")),
        WaveSweep(shape="sin", lo=0.3, hi=0.8, n=16),
    ):
        assert parse_value(sweep.render()) == sweep
