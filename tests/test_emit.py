"""Emitters: shape and content of each target."""

from __future__ import annotations

import json

import pytest

from xobpm.board import Board
from xobpm.emit import EMITTERS, EmitError, actions_for, emit
from xobpm.pedal import Rack


def _frames(rack: Rack, chain: str):
    board = Board.from_chain("b", chain)
    return board, board.resolve(rack)


def test_plan_is_one_json_object_per_frame(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=0|64|127")
    lines = emit("plan", board, rack, frames).strip().splitlines()
    assert len(lines) == 3
    first = json.loads(lines[0])
    assert first["frame"] == 0
    assert first["board"] == "b"
    assert first["axes"] == {"eq.master": 0}
    assert first["mutates"] is False


def test_plan_carries_the_mutation_verdict_per_action(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=1/germinate")
    entry = json.loads(emit("plan", board, rack, frames).strip())
    assert entry["mutates"] is True
    verdicts = {a["pedal"]: a["mutates"] for a in entry["actions"]}
    assert verdicts == {"eq": False, "germinate": True}


def test_plan_is_stable_across_runs(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=0~127@4")
    assert emit("plan", board, rack, frames) == emit("plan", board, rack, frames)


def test_env_emits_a_block_per_frame(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=0|127")
    out = emit("env", board, rack, frames)
    assert out.count("export EQ_MASTER=") == 2
    assert "# frame-0-master0" in out
    assert "export EQ_MASTER=0" in out
    assert "export EQ_MASTER=127" in out


def test_env_omits_frame_headers_when_there_is_one_frame(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=64")
    out = emit("env", board, rack, frames)
    assert "#" not in out
    assert out.strip() == "export EQ_MASTER=64\nexport EQ_THRESHOLD=64"


def test_argv_is_shell_quoted(rack: Rack) -> None:
    board, frames = _frames(rack, "probe:name=drift")
    out = emit("argv", board, rack, frames)
    assert "bin/tron-health --probe drift" in out


def test_phrase_emits_mangrove_syntax(rack: Rack) -> None:
    board, frames = _frames(rack, "scale:0.5~2.0@4")
    lines = emit("phrase", board, rack, frames).strip().splitlines()
    assert lines == ["scale:0.5", "scale:1.0", "scale:1.5", "scale:2.0"]


def test_phrase_joins_several_pedals_with_a_slash(rack: Rack) -> None:
    board, frames = _frames(rack, "scale:1.5/scale:2.0")
    # Same pedal twice collapses in values, so use the single-step form to check
    # the join separator directly.
    out = emit("phrase", board, rack, frames)
    assert "/" in out


def test_target_with_no_matching_pedals_raises(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=64")
    with pytest.raises(EmitError, match="no argv-bound"):
        emit("argv", board, rack, frames)
    with pytest.raises(EmitError, match="no phrase-bound"):
        emit("phrase", board, rack, frames)
    with pytest.raises(EmitError, match="no json-bound"):
        emit("json", board, rack, frames)


def test_unknown_target_raises(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=64")
    with pytest.raises(EmitError, match="unknown target"):
        emit("midi", board, rack, frames)


def test_every_registered_target_is_reachable() -> None:
    assert set(EMITTERS) == {"plan", "env", "argv", "json", "phrase", "easyeffects"}


def test_actions_carry_provenance(rack: Rack) -> None:
    board, frames = _frames(rack, "eq:master=64")
    action = actions_for(board, rack, frames[0])[0]
    assert action["pedal"] == "eq"
    assert action["kind"] == "env"
    assert action["values"]["master"] == 64


def test_bool_values_render_as_one_and_zero() -> None:
    from xobpm.binding import EnvBinding
    from xobpm.knob import Knob
    from xobpm.pedal import Pedal

    r = Rack()
    r.add(
        Pedal(
            name="dbg",
            knobs=(Knob(name="on", kind="bool", default=False),),
            binding=EnvBinding(keys={"on": "MANGROVE_APPARAT_DEBUG"}),
            mutates=False,
        )
    )
    board, frames = _frames(r, "dbg:on=true")
    assert "export MANGROVE_APPARAT_DEBUG=1" in emit("env", board, r, frames)


def test_json_target_emits_patch_operations() -> None:
    from xobpm.binding import JsonBinding
    from xobpm.knob import Knob
    from xobpm.pedal import Pedal

    r = Rack()
    r.add(
        Pedal(
            name="depth",
            knobs=(Knob(name="max", kind="int", lo=1, hi=8, default=8),),
            binding=JsonBinding(
                path="data-policy.json", pointers={"max": "/autonomy/max_dispatch_depth"}
            ),
        )
    )
    board, frames = _frames(r, "depth:max=1~8@3")
    documents = json.loads(emit("json", board, r, frames))
    assert len(documents) == 3
    patch = documents[0]["patches"]["data-policy.json"][0]
    assert patch == {"op": "replace", "path": "/autonomy/max_dispatch_depth", "value": 1}


def test_dsp_phrase_emission() -> None:
    from xobpm import build_automation_rack
    r = build_automation_rack()
    board, frames = _frames(r, "spatial:radius=50,stereo_width=1.5")
    phrase = emit("phrase", board, r, frames).strip()
    assert "spatial:radius=50.0m" in phrase
    assert "width=1.5x" in phrase

