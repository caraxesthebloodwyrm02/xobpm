"""Custom callables registered onto the executable surface.

The machinery under test predates this file — ``PythonBinding`` could always
describe a call and ``run._run_python`` could always perform one. What is new is
a constructor, so these tests concentrate on the two properties that make the
constructor safe to have: targets must round-trip, and registration must fail
closed.
"""

from __future__ import annotations

import pytest

from xobpm.board import Board
from xobpm.callables import FxError, dotted_target, executable_report, fx_pedal
from xobpm.knob import Knob
from xobpm.pedal import Rack
from xobpm.run import run_frames

# --------------------------------------------------------------------------
# Targets for the tests. These must stay module-level — that is the point.
# --------------------------------------------------------------------------


def sample_add(left: int = 1, right: int = 2) -> int:
    """A read-only callable: returns a value, touches nothing."""
    return left + right


def sample_writer(path: str = "") -> str:
    """Stands in for a callable that would change something."""
    return f"would write {path}"


class _Holder:
    def method(self) -> int:
        return 0


def _outer():
    def _inner() -> int:
        return 0

    return _inner


_LAMBDA = lambda: 0  # noqa: E731 - deliberately a lambda, that is what is under test


# --------------------------------------------------------------------------
# dotted_target — a plan must not name a callable it cannot resolve
# --------------------------------------------------------------------------


def test_dotted_target_round_trips_a_module_level_function():
    target = dotted_target(sample_add)
    module_name, _, attr = target.partition(":")
    assert attr == "sample_add"
    assert module_name == sample_add.__module__


def test_dotted_target_accepts_a_module_level_alias():
    alias = sample_add
    assert dotted_target(alias) == dotted_target(sample_add)


def test_dotted_target_rejects_a_method():
    with pytest.raises(FxError, match="not module-level"):
        dotted_target(_Holder.method)


def test_dotted_target_rejects_a_nested_function():
    with pytest.raises(FxError, match="not module-level"):
        dotted_target(_outer())


def test_dotted_target_rejects_a_lambda():
    # A module-level lambda has no dot in its qualname, so the round-trip check
    # rather than the qualname check is what catches it.
    with pytest.raises(FxError, match="does not resolve back"):
        dotted_target(_LAMBDA)


def test_dotted_target_rejects_a_non_callable():
    with pytest.raises(FxError, match="not callable"):
        dotted_target(42)


# --------------------------------------------------------------------------
# fx_pedal — fails closed
# --------------------------------------------------------------------------


def test_fx_pedal_without_a_verdict_mutates():
    pedal = fx_pedal("adder", sample_add)
    assert pedal.effective_mutates is True


def test_fx_pedal_read_only_when_declared():
    pedal = fx_pedal("adder", sample_add, mutates=False)
    assert pedal.effective_mutates is False


def test_fx_pedal_records_its_provenance():
    pedal = fx_pedal("adder", sample_add, mutates=False)
    assert pedal.source == "fx"
    assert pedal.binding.kind == "python"


def test_fx_pedal_rejects_a_target_without_a_colon():
    with pytest.raises(FxError):
        fx_pedal("bad", "module_only")


# --------------------------------------------------------------------------
# Execution through the ordinary frame machinery
# --------------------------------------------------------------------------


def _rack_with(pedal) -> Rack:
    rack = Rack()
    rack.add(pedal)
    return rack


def test_read_only_callable_executes_and_returns_its_value():
    rack = _rack_with(
        fx_pedal(
            "adder",
            sample_add,
            knobs=(
                Knob("left", kind="int", lo=0, hi=100, default=1),
                Knob("right", kind="int", lo=0, hi=100, default=2),
            ),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "adder:left=20,right=22")
    results = run_frames(board, rack, board.resolve(rack))

    assert len(results) == 1
    assert results[0].status == "executed"
    assert results[0].actions[0].status == "ok"
    assert results[0].actions[0].stdout == "42"


def test_mutating_callable_defers_the_whole_frame_with_no_actions():
    rack = _rack_with(
        fx_pedal("writer", sample_writer, knobs=(Knob("path", kind="str", default="x"),))
    )
    board = Board.from_chain("b", "writer:path=x")
    results = run_frames(board, rack, board.resolve(rack))

    assert results[0].status == "deferred"
    assert "writer" in results[0].reason
    # The invariant: a deferred frame has had no effect at all.
    assert results[0].actions == []


def test_knob_range_violation_surfaces_before_the_call():
    rack = _rack_with(
        fx_pedal(
            "adder",
            sample_add,
            knobs=(Knob("left", kind="int", lo=0, hi=10, default=1),),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "adder:left=999")
    with pytest.raises(Exception, match="above maximum"):
        board.resolve(rack)


# --------------------------------------------------------------------------
# The workspace bound applies to python bindings, not only to argv
# --------------------------------------------------------------------------


def test_callable_outside_the_workspace_is_refused():
    # Built-in module without __file__ location
    rack_builtin = _rack_with(fx_pedal("sq", "math:sqrt", knobs=(Knob("x", default=4.0),), mutates=False))
    board_builtin = Board.from_chain("b", "sq:x=4.0")
    results_builtin = run_frames(board_builtin, rack_builtin, board_builtin.resolve(rack_builtin))

    action_builtin = results_builtin[0].actions[0]
    assert action_builtin.status == "failed"
    # math is a built-in module (no __file__), so run.py:329's more specific
    # branch fires, not the generic "outside the workspace" one at :336.
    assert "outside the workspace" in action_builtin.detail or "built-in or namespace package" in action_builtin.detail

    # Standard library / external module with __file__ outside workspace
    rack_ext = _rack_with(
        fx_pedal(
            "quote",
            "urllib.parse:quote",
            knobs=(Knob("string", kind="str", default="a"),),
            mutates=False,
        )
    )
    board_ext = Board.from_chain("b", "quote:string=a")
    results_ext = run_frames(board_ext, rack_ext, board_ext.resolve(rack_ext))

    action_ext = results_ext[0].actions[0]
    assert action_ext.status == "failed"
    assert "outside the workspace" in action_ext.detail


# --------------------------------------------------------------------------
# The executable list
# --------------------------------------------------------------------------


def test_executable_report_separates_runnable_from_deferred():
    rack = Rack()
    rack.add(fx_pedal("ok", sample_add, mutates=False))
    rack.add(fx_pedal("nope", sample_writer))
    report = {entry["pedal"]: entry for entry in executable_report(rack)}

    assert report["ok"]["executable"] is True
    assert "reason" not in report["ok"]
    assert report["nope"]["executable"] is False
    # The reason no longer distinguishes "declared mutating" from
    # "mutates by default" — the binding is the only authority, and
    # a Python binding that didn't get mutates=False reports mutating.
    # The audit (Bypass A) closed the path that used to make that
    # distinction reachable from a loaded rack.
    assert "mutating" in report["nope"]["reason"]


def test_executable_report_is_sorted_and_carries_knob_names():
    rack = Rack()
    rack.add(fx_pedal("zebra", sample_add, mutates=False))
    rack.add(fx_pedal("alpha", sample_add, knobs=(Knob("left", kind="int"),), mutates=False))
    report = executable_report(rack)

    assert [e["pedal"] for e in report] == ["alpha", "zebra"]
    assert report[0]["knobs"] == ["left"]
