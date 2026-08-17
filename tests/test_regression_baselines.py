"""
Regression & Determinism Baseline Test Suite for xobpm
======================================================

Ensures byte-stable determinism, platform-independent float precision,
fail-closed error semantics, and circuit breaker failover locks.
"""

import json

import pytest

from xobpm import (
    Board,
    CircuitState,
    ExpSweep,
    Knob,
    KnobRangeError,
    KnobTypeError,
    WaveSweep,
    build_automation_rack,
    create_live_session,
)


class TestDeterminismAndPrecisionBaselines:
    """Asserts that parameter frame compilation is 100% deterministic and byte-stable across platforms."""

    def test_exp_sweep_reproducibility_and_precision(self) -> None:
        """ExpSweep must yield identical rounded values across runs."""
        sweep = ExpSweep(lo=20.0, hi=20000.0, n=7)
        vals_1 = sweep.values()
        vals_2 = sweep.values()
        assert vals_1 == vals_2
        assert len(vals_1) == 7
        assert vals_1[0] == 20.0
        assert vals_1[-1] == 20000.0
        # Check no float trailing noise (e.g. 0.30000000000000004)
        for v in vals_1:
            assert len(str(v).split(".")[-1]) <= 12

    def test_wave_sweep_symmetry_and_stability(self) -> None:
        """Sine wave sweep must maintain exact symmetry over one full period."""
        sweep = WaveSweep(shape="sin", lo=0.0, hi=10.0, n=8)
        vals = sweep.values()
        assert len(vals) == 8
        # Midpoint of sine wave period
        assert vals[0] == 5.0
        assert vals[2] == 10.0
        assert vals[4] == 5.0
        assert vals[6] == 0.0

    def test_board_resolution_byte_stability(self) -> None:
        """Resolving a complex swept board must emit byte-identical JSON plans."""
        rack = build_automation_rack()
        dsl = "spatial:radius=25^5000@4/series_filter:lpf_cutoff=20000^800@4"
        board = Board.from_chain("regression_board", dsl)

        frames_a = [f.to_dict() for f in board.resolve(rack)]
        frames_b = [f.to_dict() for f in board.resolve(rack)]

        json_a = json.dumps(frames_a, sort_keys=True)
        json_b = json.dumps(frames_b, sort_keys=True)
        assert json_a == json_b


class TestBoundaryAndSafetyRegression:
    """Ensures knobs and pedals enforce type, range, and fail-closed safety constraints."""

    def test_knob_range_violations_fail_closed(self) -> None:
        """Knob must raise KnobRangeError on out-of-bounds scalar values."""
        knob = Knob(name="cutoff", kind="float", lo=20.0, hi=20000.0)
        with pytest.raises(KnobRangeError):
            knob.coerce(10.0)
        with pytest.raises(KnobRangeError):
            knob.coerce(25000.0)

    def test_knob_type_coercion_and_rejection(self) -> None:
        """Knob must coerce valid numeric representations and reject invalid types."""
        knob_int = Knob(name="steps", kind="int", lo=1, hi=100)
        assert knob_int.coerce("16") == 16
        assert knob_int.coerce(32) == 32
        with pytest.raises(KnobTypeError):
            knob_int.coerce("invalid_integer")

        knob_bool = Knob(name="active", kind="bool")
        assert knob_bool.coerce("true") is True
        assert knob_bool.coerce("FALSE") is False
        assert knob_bool.coerce(True) is True
        with pytest.raises(KnobTypeError):
            knob_bool.coerce("neither_true_nor_false")

    def test_circuit_breaker_failover_lock(self) -> None:
        """Tripped circuit must remain locked on fallback route until deliberate recovery."""
        session = create_live_session("regression-circuit-node")

        # Trip circuit with high stress
        session.modulate_health(delta_health=-0.95, delta_trust=-0.95, reason="SEVERE_ANOMALY")
        assert session.routing.circuit_state == CircuitState.OPEN
        assert session.routing.active_route == session.routing.fallback_route
        assert session.routing.crossfader == 1.0

        # Small minor positive jitter must NOT prematurely reset circuit
        session.modulate_health(delta_health=0.05, delta_trust=0.05, reason="MINOR_NOISE_PULSE")
        assert session.routing.circuit_state == CircuitState.OPEN
        assert session.routing.active_route == session.routing.fallback_route

        # Explicit recovery pulse must unlock circuit
        session.recover_session(step_boost=0.95)
        assert session.routing.circuit_state == CircuitState.CLOSED
        assert session.routing.active_route == session.routing.primary_route
        assert session.routing.crossfader == 0.0
