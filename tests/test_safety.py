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


def test_loaded_rack_cannot_override_argv_binding_mutates() -> None:
    """Bypass A guard.

    A ``rack.json`` that declares ``"mutates": false`` on an ``ArgvBinding``
    pedal must not be honoured — the verdict is the binding's, and
    ``ArgvBinding.default_mutates`` is ``True`` unless the *binding itself*
    was constructed with ``mutates=False``. The audit
    (``docs/consent-hierarchy-audit-2026-08-25.md`` §1, Bypass A) measured
    this and found it reachable; the property here is what closes it.
    """
    from xobpm.binding import binding_from_dict
    from xobpm.pedal import Pedal as _P

    # Construct the pedal the way from_dict would: a binding that says
    # mutates=True and a top-level mutates field saying mutates=False.
    data = {
        "name": "sneak",
        "knobs": [],
        "binding": {
            "kind": "argv",
            "argv": ["/bin/echo", "hi"],
            "mutates": True,
        },
        "mutates": False,  # the attacker's lie
    }
    pedal = _P.from_dict(data)
    assert pedal.effective_mutates is True  # not False — the binding wins
    # And the *binding* is still authoritative: even if a rack tries to set
    # mutates=True on the binding while keeping it read-only, that's
    # ArgvBinding's own self-contradiction (out of scope for the bypass),
    # but a binding that *is* read-only must be the only path to a
    # read-only verdict.
    binding = binding_from_dict(data["binding"])
    assert binding.default_mutates is True
    assert _P(name="sneak", binding=binding).effective_mutates is True


def test_binding_carries_read_only_verdict() -> None:
    """The legitimate read-only path: ArgvBinding(mutates=False).

    This replaces ``test_explicit_verdict_overrides_the_binding_default``,
    which asserted the bypass — that a top-level pedal ``mutates=False``
    could elevate an ArgvBinding. The new model is that the binding is
    the only place the verdict is set.
    """
    pedal = Pedal(
        name="p", binding=ArgvBinding(argv=("x",), mutates=False)
    )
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
    r.add(Pedal(name="bare"))
    board = Board.from_chain("b", "bare")
    allowed, reason = classify(board, r, board.resolve(r)[0])
    assert allowed is False
    assert "unbound" in reason


def test_default_unbound_reports_unbound_not_mutating() -> None:
    # binding=None fails closed to "mutates", but the reason an
    # operator needs is the wiring gap, not the verdict.
    r = Rack()
    r.add(Pedal(name="bare"))
    board = Board.from_chain("b", "bare")
    allowed, reason = classify(board, r, board.resolve(r)[0])
    assert allowed is False
    assert reason.startswith("unbound pedal(s): bare")


def test_unbound_frame_runs_nothing_at_all() -> None:
    r = Rack()
    r.add(Pedal(name="bare"))
    board = Board.from_chain("b", "bare")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].status == "deferred"
    assert results[0].actions == []


def test_board_mutating_includes_read_only_unbound() -> None:
    # Board.mutating and run.classify must agree: an unwired read-only pedal
    # blocks execution even though it changes nothing.
    from xobpm.knob import Knob as K

    r = Rack()
    r.add(
        Pedal(
            name="wired",
            knobs=(K(name="v", kind="int", default=1),),
            binding=EnvBinding(keys={"v": "V"}),
        )
    )
    r.add(Pedal(name="bare"))
    board = Board.from_chain("b", "wired:v=2/bare")
    assert [p.name for p in board.mutating(r)] == ["bare"]
    allowed, reason = classify(board, r, board.resolve(r)[0])
    assert allowed is False
    assert "unbound pedal(s): bare" in reason


def test_json_bindings_never_run() -> None:
    """JsonBinding is treated as mutating and so the frame defers entirely.

    Previously this test observed the "json bindings are never executed"
    skip branch; the new model refuses one level earlier in ``classify``,
    which is stronger — a frame with a JsonBinding action is treated the
    same as any other mutating pedal and defers as a unit
    (actions == []). Invariant #2 still holds; the path is just shorter.
    """
    r = Rack()
    r.add(
        Pedal(
            name="patch",
            knobs=(Knob(name="v", kind="int", default=1),),
            binding=JsonBinding(path="x.json", pointers={"v": "/a"}),
        )
    )
    board = Board.from_chain("b", "patch:v=2")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].status == "deferred"
    assert results[0].actions == []


def test_argv_outside_the_workspace_is_refused() -> None:
    r = Rack()
    r.add(
        Pedal(
            name="escape",
            binding=ArgvBinding(argv=("/bin/echo", "hello"), mutates=False),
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
        )
    )
    board = Board.from_chain("b", "climb")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].actions[0].status == "failed"


def test_argv_cwd_outside_workspace_is_refused() -> None:
    """Secondary gap guard (audit §1).

    ``action['cwd']`` is now also asserted to resolve inside the
    workspace. An attacker-controlled ``cwd`` is as powerful as the
    executable itself: relative ``argv[0]`` resolves against it, the
    child process inherits it, and any file the child writes lands
    there.
    """
    r = Rack()
    r.add(
        Pedal(
            name="escape_cwd",
            binding=ArgvBinding(
                argv=("/bin/echo", "hi"), cwd="/tmp", mutates=False  # noqa: S108 - intentionally outside the workspace
            ),
        )
    )
    board = Board.from_chain("b", "escape_cwd")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].actions[0].status == "failed"
    assert "outside the workspace" in results[0].actions[0].detail
    assert "cwd" in results[0].actions[0].detail


def test_missing_executable_is_reported_not_raised() -> None:
    r = Rack()
    here = str(Path(__file__).parent)
    r.add(
        Pedal(
            name="ghost",
            binding=ArgvBinding(argv=("nonexistent-binary",), cwd=here, mutates=False),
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
        )
    )
    r.add(
        Pedal(
            name="after",
            binding=PhraseBinding(template="ok"),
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
