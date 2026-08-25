"""Phase 2 flipped — dsp_adapter 97%+ emit/knob/pedal/chain 96% → 100% (2 of 2-1-5-3-7)."""

from __future__ import annotations

import pytest

from xobpm.binding import ArgvBinding, JsonBinding, PhraseBinding
from xobpm.board import Board
from xobpm.chain import ChainError, parse_chain
from xobpm.emit import EmitError, actions_for, emit, emit_argv, emit_env, emit_json, emit_phrase
from xobpm.knob import Knob, KnobError, KnobTypeError
from xobpm.pedal import Pedal, Rack


def test_emit_env_with_argv_env_and_cwd():
    # emit.py:50-52 binding.cwd + env → covers argv env+ cwd branch
    rack = Rack()
    rack.add(
        Pedal(
            name="p",
            knobs=(Knob("x", kind="int", lo=0, hi=10, default=1),),
            binding=ArgvBinding(argv=["echo", "{x}"], env={"E": "{x}"}, cwd="/tmp"),
        )
    )
    board = Board.from_chain("b", "p:x=2")
    frames = board.resolve(rack)
    acts = actions_for(board, rack, frames[0])
    assert acts[0]["kind"] == "argv"
    assert acts[0]["env"]["E"] == "2"
    assert acts[0]["cwd"] == "/tmp"
    # also emit_env should now see env from argv
    txt = emit_env(board, rack, frames)
    assert "E=" in txt


def test_emit_unrecognised_binding():
    # emit.py:67-68 unrecognised binding → EmitError
    class FakeBinding:
        kind = "weird"

    rack = Rack()
    rack.add(Pedal(name="q", knobs=(), binding=FakeBinding()))  # type: ignore[arg-type]
    board = Board.from_chain("b", "q")
    frames = board.resolve(rack)
    with pytest.raises((EmitError, AttributeError)):
        actions_for(board, rack, frames[0])


def test_emit_argv_and_json_and_phrase_empty_errors():
    rack = Rack()
    rack.add(Pedal(name="s", knobs=(Knob("r", kind="float", lo=0, hi=10, default=1.0),), binding=PhraseBinding(template="hi {r}")))
    board = Board.from_chain("b", "s:r=1")
    frames = board.resolve(rack)
    # emit_argv on phrase-only board → error 135 branch (multi handling)
    with pytest.raises(EmitError, match="no argv"):
        emit_argv(board, rack, frames)
    with pytest.raises(EmitError, match="no json"):
        emit_json(board, rack, frames)
    # emit_phrase succeeds, but env on same board → error
    with pytest.raises(EmitError, match="no env"):
        emit_env(board, rack, frames)
    assert "hi" in emit_phrase(board, rack, frames)
    # unknown target → emit 204
    with pytest.raises(EmitError, match="unknown target"):
        emit("nope", board, rack, frames)


def test_emit_json_with_binding():
    rack = Rack()
    rack.add(Pedal(name="j", knobs=(Knob("v", kind="int", lo=0, hi=10, default=1),), binding=JsonBinding(path="/tmp/a.json", pointers={"v": "/a"})))
    board = Board.from_chain("b", "j:v=2")
    frames = board.resolve(rack)
    txt = emit_json(board, rack, frames)
    assert "replace" in txt


def test_knob_int_strip_and_default_empty_and_clamp():
    # knob.py:95 strip, 141 clamp lo, 189 render empty string default
    k = Knob(name="n", kind="int", lo=0, hi=10, default=5)
    assert k.cast("  7 ") == 7  # 95 branch
    assert k.clamp(-5) == 0  # 141 branch
    ke = Knob(name="e", kind="str", default="")
    assert ' = ""' in ke.render()  # 189
    with pytest.raises(KnobError, match="unknown kind"):
        Knob(name="x", kind="weird")  # type: ignore[arg-type]
    with pytest.raises(KnobTypeError):
        Knob(name="b", kind="bool").cast("maybe")


def test_chain_error_branches():
    # chain.py:82 unbalanced ), 132 empty set, 150-151 wave sweep error, 160-161 linear error
    with pytest.raises(ChainError, match="unbalanced"):
        parse_chain("a:sin(0.3,0.8")
    with pytest.raises(ChainError, match="empty value"):
        parse_chain("a:1||2")
    with pytest.raises(ChainError, match="malformed"):
        parse_chain("a:sin(bad)")
    with pytest.raises(ChainError, match="malformed"):
        parse_chain("a:1~bad")
    with pytest.raises(ChainError, match="stray"):
        parse_chain("a:1@5@6")
    # 82,132 covered via split_args and parse_value
    from xobpm.chain import split_args

    with pytest.raises(ChainError, match="unbalanced"):
        split_args("a,b) ,c")
    # expand_chain error for positional
    from xobpm.chain import expand_chain

    rack = Rack()
    rack.add(Pedal(name="p", knobs=(Knob("x", kind="int", lo=0, hi=10, default=1),), binding=PhraseBinding(template="{x}")))
    with pytest.raises(ChainError, match="only supports named"):
        expand_chain(rack, parse_chain("p:1"))


def test_pedal_duplicate_and_unbound_and_empty():
    # pedal.py:51 duplicate knob, 55 empty name, 87 unbound, 150 etc
    with pytest.raises(Exception, match="duplicate"):
        Pedal(name="p", knobs=(Knob("x", kind="int"), Knob("x", kind="int")))
    with pytest.raises(Exception, match="non-empty"):
        Pedal(name="", knobs=())
    rack = Rack()
    rack.add(Pedal(name="u", knobs=(), binding=None))
    board = Board.from_chain("b", "u")
    frames = board.resolve(rack)
    acts = actions_for(board, rack, frames[0])
    assert acts[0]["kind"] == "unbound"
    # pedal render with doc
    p = Pedal(name="r", knobs=(Knob("x", kind="int", lo=0, hi=5, default=2, unit="x", doc="d"),), binding=PhraseBinding(template="{x}"), doc="hello")
    assert "hello" in p.render()


def test_dsp_adapter_delay_bypass():
    # dsp_adapter.py:128-129 delay present -> order append
    from xobpm.automation import build_automation_rack

    rack = build_automation_rack()
    board = Board.from_chain("b", "ping_pong_delay:wet_dry=0.5,feedback=0.5/thermal_washout:solar_elevation=-2")
    frames = board.resolve(rack)
    from xobpm.dsp_adapter import EasyEffectsPresetGenerator

    preset = EasyEffectsPresetGenerator.frame_to_preset(frames[0])
    assert "delay" in preset["output"]["plugins_order"]
    assert preset["output"]["delay"]["bypass"] is False
