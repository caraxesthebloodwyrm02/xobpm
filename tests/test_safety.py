"""The execute/emit split, and the bounds on what may ever run.

These are the tests that matter if anything here is wrong. xobpm's whole claim
is that it will not fire a mutating action, so each of those claims is asserted
directly rather than inferred from a happy path.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xobpm.binding import (
    ArgvBinding,
    EnvBinding,
    JsonBinding,
    PhraseBinding,
    PythonBinding,
)
from xobpm.board import Board
from xobpm.knob import Knob
from xobpm.pedal import Pedal, Rack
from xobpm.run import classify, run_frames


def test_unknown_mutation_fails_closed() -> None:
    # A pedal with no explicit verdict and an argv binding that does not declare
    # one must be treated as mutating.
    pedal = Pedal(name="mystery", binding=ArgvBinding(argv=("bin/whatever",)))
    assert pedal.effective_mutates is True


def test_unbound_pedal_fails_closed() -> None:
    assert Pedal(name="bare").effective_mutates is True


def test_binding_defaults_are_conservative() -> None:
    assert EnvBinding().default_mutates is False
    assert PhraseBinding().default_mutates is False
    assert JsonBinding().default_mutates is True
    assert ArgvBinding().default_mutates is True
    assert PythonBinding(target="m:f").default_mutates is True


def test_explicit_verdict_overrides_the_binding_default() -> None:
    pedal = Pedal(name="p", binding=ArgvBinding(argv=("x",)), mutates=False)
    assert pedal.effective_mutates is False


def test_one_mutating_pedal_defers_the_whole_frame(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=64/germinate")
    frames = board.resolve(rack)
    allowed, reason = classify(board, rack, frames[0])
    assert allowed is False
    assert "germinate" in reason


def test_a_deferred_frame_runs_nothing_at_all(rack: Rack) -> None:
    # Partial execution would leave the world in a state the plan never described.
    board = Board.from_chain("b", "eq:master=64/germinate")
    results = run_frames(board, rack, board.resolve(rack))
    assert len(results) == 1
    assert results[0].status == "deferred"
    assert results[0].actions == []


def test_unbound_pedals_defer_the_frame() -> None:
    r = Rack()
    r.add(Pedal(name="bare", mutates=False))
    board = Board.from_chain("b", "bare")
    allowed, reason = classify(board, r, board.resolve(r)[0])
    assert allowed is False
    assert "unbound" in reason


def test_json_bindings_are_never_executed() -> None:
    r = Rack()
    r.add(
        Pedal(
            name="patch",
            knobs=(Knob(name="v", kind="int", default=1),),
            binding=JsonBinding(path="x.json", pointers={"v": "/a"}),
            mutates=False,  # even when forced read-only, applying a patch is not ours
        )
    )
    board = Board.from_chain("b", "patch:v=2")
    results = run_frames(board, r, board.resolve(r))
    action = results[0].actions[0]
    assert action.status == "skipped"
    assert "never executed" in action.detail


def test_argv_outside_the_workspace_is_refused() -> None:
    r = Rack()
    r.add(
        Pedal(
            name="escape",
            binding=ArgvBinding(argv=("/bin/echo", "hello"), mutates=False),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "escape")
    results = run_frames(board, r, board.resolve(r))
    action = results[0].actions[0]
    assert action.status == "failed"
    assert "outside the workspace" in action.detail


def test_traversal_cannot_escape_the_workspace() -> None:
    r = Rack()
    r.add(
        Pedal(
            name="climb",
            binding=ArgvBinding(argv=("../../../../bin/echo",), cwd=".", mutates=False),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "climb")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].actions[0].status == "failed"


def test_missing_executable_is_reported_not_raised() -> None:
    r = Rack()
    here = str(Path(__file__).parent)
    r.add(
        Pedal(
            name="ghost",
            binding=ArgvBinding(argv=("nonexistent-binary",), cwd=here, mutates=False),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "ghost")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].actions[0].status == "failed"
    assert "not found" in results[0].actions[0].detail


def test_a_failed_action_skips_the_rest_of_its_frame() -> None:
    r = Rack()
    here = str(Path(__file__).parent)
    r.add(
        Pedal(
            name="ghost",
            binding=ArgvBinding(argv=("nonexistent-binary",), cwd=here, mutates=False),
            mutates=False,
        )
    )
    r.add(
        Pedal(
            name="after",
            binding=PhraseBinding(template="ok"),
            mutates=False,
        )
    )
    board = Board.from_chain("b", "ghost/after")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].status == "failed"
    assert [a.status for a in results[0].actions] == ["failed", "skipped"]


def test_python_binding_requires_a_module_and_attribute() -> None:
    from xobpm.binding import BindingError

    with pytest.raises(BindingError):
        PythonBinding(target="just_a_module")


def test_phrase_rendering_is_the_whole_action(rack: Rack) -> None:
    board = Board.from_chain("b", "scale:1.5")
    results = run_frames(board, rack, board.resolve(rack))
    assert results[0].status == "executed"
    assert results[0].actions[0].stdout == "scale:1.5"


def test_missing_placeholder_is_reported() -> None:
    from xobpm.binding import BindingError

    with pytest.raises(BindingError, match="no value for placeholder"):
        PhraseBinding(template="scale:{missing}").render({})
