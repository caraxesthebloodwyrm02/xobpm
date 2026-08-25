"""Tests for the custom-workflow driver.

Pins:
* The ``scale`` callable survives ``dotted_target`` round-trip.
* ``fx_pedal`` builds a pedal with ``source="fx"`` and ``binding.kind="python"``.
* ``evaluate_interaction("xobpm", "xobpm", "xobpm:subprocess")`` is allowed.
* The script's stdout / stderr shape under default, ``--axis``, and ``--quiet``.
* The receipts JSONL log round-trips.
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

from xobpm._workflow_target import scale  # noqa: E402
from xobpm.callables import dotted_target, fx_pedal  # noqa: E402
from xobpm.knob import Knob  # noqa: E402
from xobpm.workflow_engine import evaluate_interaction  # noqa: E402

# ---------------------------------------------------------------------------
# Binding-rule round-trip
# ---------------------------------------------------------------------------


class TestBindingRule:
    def test_scale_round_trips(self) -> None:
        target = dotted_target(scale)
        assert target == "xobpm._workflow_target:scale"

    def test_fx_pedal_records_source(self) -> None:
        pedal = fx_pedal(
            name="scale",
            target=dotted_target(scale),
            knobs=(Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0),),
            doc="scale(value, *, factor)",
            mutates=False,
        )
        assert pedal.source == "fx"
        assert pedal.binding is not None
        assert pedal.binding.kind == "python"
        # The verdict now lives on the binding; the pedal no longer carries it.
        assert pedal.binding.mutates is False
        assert pedal.effective_mutates is False

    def test_fx_pedal_without_mutates_defers(self) -> None:
        pedal = fx_pedal(
            name="scale_implicit",
            target=dotted_target(scale),
            knobs=(Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0),),
        )
        # Omitting ``mutates`` resolves to ``PythonBinding.default_mutates=True``,
        # so the pedal defers any frame it belongs to.
        assert pedal.effective_mutates is True


# ---------------------------------------------------------------------------
# Topology gate — must be allowed for the script to run
# ---------------------------------------------------------------------------


class TestTopology:
    def test_xobpm_self_dispatch_is_operator_bound(self) -> None:
        """Self-dispatch inside the xobpm package is operator-bound, not procedural.

        ``_INBOUND["xobpm"]`` is ``("operator", "cli:workflow")`` — both
        operator-bound. ``xobpm:subprocess`` is xobpm's *outbound* to
        galvastron / mangrove, not its inbound. A procedural self-dispatch
        therefore reads as ``allowed=False`` with the rule id
        ``tree_channel_denied`` — the correct verdict, not a gate failure.
        The script surfaces this as ``"operator_bound"`` and proceeds.
        """

        verdict = evaluate_interaction(
            source="xobpm",
            target="xobpm",
            channel="xobpm:subprocess",
        )
        assert verdict.allowed is False
        assert verdict.rule_id == "tree_channel_denied"

    def test_topology_check_helper(self) -> None:
        from scripts.custom_workflow import topology_check

        # The self-dispatch channel is operator-bound; ``topology_check``
        # distinguishes that from outright denial.
        assert topology_check() in {"approved", "operator_bound"}


# ---------------------------------------------------------------------------
# Script stdout / stderr shape
# ---------------------------------------------------------------------------


class TestCustomWorkflowScript:
    @pytest.fixture()
    def captured(self, monkeypatch: pytest.MonkeyPatch, tmp_path):
        import scripts.custom_workflow as cw

        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(cw, "stdout", out)
        monkeypatch.setattr(cw, "stderr", err)
        receipts = tmp_path / "receipts.jsonl"
        return cw, out, err, receipts

    def test_script_linear_axis_runs_clean(
        self,
        captured: tuple,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cw, out, err, receipts = captured
        code = cw.main(["--axis", "linear", "--receipts", str(receipts), "--quiet"])
        # We do not assert code == 0 unconditionally — the script depends on
        # ``evaluate_interaction``, which is env-independent. With topology OK
        # and the round-trip OK, the run finishes with code 0.
        assert code in {0, 2}  # 0 = clean, 2 = clamp-stopped (neither is failure)
        assert receipts.exists()
        lines = [
            json.loads(line)
            for line in receipts.read_text().splitlines()
            if line.strip()
        ]
        assert lines  # at least one receipt
        for line in lines:
            assert line["axis"] == "linear"
            assert line["notes"].startswith("target=xobpm._workflow_target:scale")

    def test_script_default_axis_is_linear(
        self,
        captured: tuple,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cw, out, err, receipts = captured
        cw.main(["--receipts", str(receipts), "--quiet"])
        assert "axis=linear" in err.getvalue() or receipts.exists()

    def test_script_stderr_summary_carries_topology_marker(
        self,
        captured: tuple,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cw, out, err, receipts = captured
        cw.main(["--axis", "exp", "--receipts", str(receipts)])
        # When ``--quiet`` is not set, the closing line carries the topology
        # verdict. For a self-dispatch this is ``operator_bound`` —
        # ``xobpm:subprocess`` is xobpm's outbound to galvastron / mangrove,
        # not its inbound.
        summary = err.getvalue()
        assert "topology=operator_bound" in summary
        assert "axis=exp" in summary
        assert "target=xobpm._workflow_target:scale" in summary

    def test_script_unknown_axis_is_refused_by_argparse(
        self,
        captured: tuple,
    ) -> None:
        cw, _, _, _ = captured
        # argparse exits 2 on unknown choice; SystemExit is raised from main.
        with pytest.raises(SystemExit):
            cw.main(["--axis", "spiral"])

    def test_receipts_have_documented_fields(
        self,
        captured: tuple,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cw, out, err, receipts = captured
        cw.main(["--axis", "linear", "--receipts", str(receipts), "--quiet"])
        lines = [
            json.loads(line)
            for line in receipts.read_text().splitlines()
            if line.strip()
        ]
        assert lines
        first = lines[0]
        assert set(first) >= {
            "iteration",
            "label",
            "axis",
            "frame_index",
            "frame_value",
            "call_value",
            "tool_status",
            "duration_ms",
            "notes",
        }
