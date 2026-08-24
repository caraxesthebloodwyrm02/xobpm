"""Tests for xobpm.sweep_axes — dimensional variant contrast.

Pins the four reference axes' frame counts, the clamping behaviour, the
``on_axis`` filter, and the JSON round-trip shape. Mirrors the writer-seam
pattern from ``tests/test_local_mcp.py`` and ``tests/test_demo_classes.py``.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from xobpm.knob import Knob  # noqa: E402
from xobpm.sweep_axes import (  # noqa: E402
    AXIS_EXP,
    AXIS_LINEAR,
    AXIS_SET,
    AXIS_WAVE,
    AxisSpec,
    SweepAxisError,
    expand_axis,
    expand_callable_axis,
    reference_axis_specs,
)


@pytest.fixture()
def factor_knob() -> Knob:
    return Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0)


@pytest.fixture()
def int_knob() -> Knob:
    return Knob(name="n", kind="int", lo=0, hi=10, default=1)


class TestExpandCallableAxis:
    def test_linear_axis_has_five_frames(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob, on_axis=AXIS_LINEAR)
        assert out == {AXIS_LINEAR: [0.0, 0.25, 0.5, 0.75, 1.0]}

    def test_exp_axis_has_four_frames(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob, on_axis=AXIS_EXP)
        assert AXIS_EXP in out
        assert len(out[AXIS_EXP]) == 4
        assert out[AXIS_EXP][0] == pytest.approx(0.01)
        assert out[AXIS_EXP][-1] == pytest.approx(1.0)

    def test_set_axis_has_five_frames(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob, on_axis=AXIS_SET)
        assert out == {AXIS_SET: [0.1, 0.25, 0.5, 0.75, 1.0]}

    def test_wave_axis_has_eight_frames(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob, on_axis=AXIS_WAVE)
        assert AXIS_WAVE in out
        assert len(out[AXIS_WAVE]) == 8
        # Wave returns to its start; sin(0)=0.5 → first frame is ~0.5
        assert out[AXIS_WAVE][0] == pytest.approx(0.5, abs=1e-6)

    def test_all_axes_default_returns_four_keys(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob)
        assert set(out) == {AXIS_LINEAR, AXIS_EXP, AXIS_SET, AXIS_WAVE}
        total = sum(len(v) for v in out.values())
        assert total == 5 + 4 + 5 + 8

    def test_int_knob_casts_through_clamp(self, int_knob: Knob) -> None:
        out = expand_callable_axis(knob=int_knob, on_axis=AXIS_LINEAR)
        # LinearSweep(0,1,5) values are [0, 0.25, 0.5, 0.75, 1.0]; clamp on
        # an int knob casts to int and clamps to [0, 10]. Expected: [0, 0, 0, 0, 1].
        assert out[AXIS_LINEAR] == [0, 0, 0, 0, 1]

    def test_str_knob_is_refused(self) -> None:
        knob = Knob(name="label", kind="str", default="x")
        with pytest.raises(SweepAxisError, match="numeric"):
            reference_axis_specs(knob)

    def test_unknown_axis_filter_is_refused(self, factor_knob: Knob) -> None:
        with pytest.raises(SweepAxisError, match="unknown axis"):
            expand_callable_axis(knob=factor_knob, on_axis="spiral")


class TestExpandAxisDirect:
    """Direct ``expand_axis`` exercises — independent of the reference set."""

    def test_expand_axis_with_explicit_spec(self, factor_knob: Knob) -> None:
        from xobpm.sweep import LinearSweep

        spec = AxisSpec(label="custom", knob=factor_knob, sweep=LinearSweep(0.0, 2.0, 3))
        values = expand_axis(spec)
        assert values == [0.0, 1.0, 2.0]

    def test_expand_axis_clamp_pulls_out_of_range(self, factor_knob: Knob) -> None:
        from xobpm.sweep import LinearSweep

        # Sweep extends to 6.0 but knob hi is 4.0 — clamp should pull 6.0 back to 4.0.
        spec = AxisSpec(label="clamp", knob=factor_knob, sweep=LinearSweep(0.0, 6.0, 4))
        values = expand_axis(spec)
        assert values[-1] == 4.0  # clamped from 6.0

    def test_supplying_both_axis_specs_and_knob_is_refused(
        self, factor_knob: Knob
    ) -> None:
        with pytest.raises(SweepAxisError, match="not both"):
            expand_callable_axis(
                axis_specs=reference_axis_specs(factor_knob), knob=factor_knob
            )

    def test_supplying_neither_is_refused(self) -> None:
        with pytest.raises(SweepAxisError, match="supply either"):
            expand_callable_axis()


class TestJsonRoundTrip:
    """The contrast matrix must serialise to JSON without loss."""

    def test_contrast_matrix_round_trips(self, factor_knob: Knob) -> None:
        out = expand_callable_axis(knob=factor_knob)
        blob = json.dumps(out)
        restored = json.loads(blob)
        assert set(restored) == {AXIS_LINEAR, AXIS_EXP, AXIS_SET, AXIS_WAVE}
        assert restored[AXIS_LINEAR] == out[AXIS_LINEAR]
        assert restored[AXIS_SET] == out[AXIS_SET]


class TestScriptsWriterSeam:
    """Mirror the writer-seam monkeypatch pattern for ``function_sweeps.py``."""

    @pytest.fixture()
    def captured(self, monkeypatch: pytest.MonkeyPatch) -> tuple[io.StringIO, io.StringIO]:
        import scripts.function_sweeps as fs

        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(fs, "stdout", out)
        monkeypatch.setattr(fs, "stderr", err)
        return out, err

    def test_function_sweeps_default_runs_all_axes(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        import scripts.function_sweeps as fs

        code = fs.main([])
        out, err = captured
        assert code == 0
        text = out.getvalue()
        assert "=== FUNCTION SWEEPS — DIMENSIONAL VARIANT CONTRAST ===" in text
        for axis in (AXIS_LINEAR, AXIS_EXP, AXIS_SET, AXIS_WAVE):
            assert f"axis={axis}" in text
        summary = err.getvalue()
        assert "function_sweeps: axes=4 frames=22" in summary

    def test_function_sweeps_axis_filter(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        import scripts.function_sweeps as fs

        code = fs.main(["--axis", AXIS_WAVE])
        out, err = captured
        assert code == 0
        text = out.getvalue()
        assert f"axis={AXIS_WAVE} (filtered)" in text
        # Only the wave axis is rendered.
        assert f"axis={AXIS_LINEAR} frames=5" not in text
        summary = err.getvalue()
        assert "function_sweeps: axes=1 frames=8" in summary

    def test_function_sweeps_json_shape(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        import scripts.function_sweeps as fs

        code = fs.main(["--json"])
        out, _ = captured
        assert code == 0
        report = json.loads(out.getvalue())
        assert set(report["axes"]) == {AXIS_LINEAR, AXIS_EXP, AXIS_SET, AXIS_WAVE}
        assert report["axis_count"] == 4
        assert report["frame_count"] == 22
        # Every axis carries a list of dicts with the expected keys.
        for axis_rows in report["axes"].values():
            assert isinstance(axis_rows, list)
            for row in axis_rows:
                assert set(row) == {"frame_index", "value", "output"}
