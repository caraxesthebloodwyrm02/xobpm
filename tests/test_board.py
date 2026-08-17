"""Board resolution: positional mapping, defaults, expansion, and the cap."""

from __future__ import annotations

import pytest

from xobpm.board import DEFAULT_MAX_FRAMES, Board, BoardError
from xobpm.knob import KnobRangeError
from xobpm.pedal import Pedal, PedalError, Rack


def test_unswept_board_resolves_to_one_frame(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=100").resolve(rack)
    assert len(frames) == 1
    assert frames[0].values["eq"]["master"] == 100
    assert frames[0].axes == {}


def test_defaults_fill_unset_knobs(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=100").resolve(rack)
    # threshold was never mentioned but has a default.
    assert frames[0].values["eq"]["threshold"] == 64


def test_positional_arguments_map_by_knob_order(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:100,32").resolve(rack)
    assert frames[0].values["eq"] == {"master": 100, "threshold": 32}


def test_values_are_cast_to_knob_kind(rack: Rack) -> None:
    frames = Board.from_chain("b", "scale:1.5").resolve(rack)
    assert frames[0].values["scale"]["factor"] == 1.5
    assert isinstance(frames[0].values["scale"]["factor"], float)


def test_single_sweep_expands(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=0~127@5").resolve(rack)
    assert len(frames) == 5
    assert [f.values["eq"]["master"] for f in frames] == [0, 31, 63, 95, 127]


def test_product_across_two_sweeps(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=0|127,threshold=0|64|127")
    frames = board.resolve(rack)
    assert len(frames) == 6
    assert board.frame_count(rack) == 6


def test_sweeps_across_separate_pedals_multiply(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=0|127/scale:1.0|2.0|3.0").resolve(rack)
    assert len(frames) == 6


def test_expansion_order_is_deterministic(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=0|127,threshold=0|64")
    once = [f.flat() for f in board.resolve(rack)]
    twice = [f.flat() for f in board.resolve(rack)]
    assert once == twice
    # Last axis varies fastest.
    assert [f["eq.threshold"] for f in once] == [0, 64, 0, 64]


def test_axes_record_only_what_varied(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=0~127@3").resolve(rack)
    assert all(set(f.axes) == {"eq.master"} for f in frames)
    assert frames[1].axes["eq.master"] == 63


def test_frame_labels_are_distinct_and_name_the_axis(rack: Rack) -> None:
    frames = Board.from_chain("b", "eq:master=0|64|127").resolve(rack)
    labels = [f.label() for f in frames]
    assert len(set(labels)) == 3
    assert "master" in labels[0]


def test_cap_refuses_rather_than_truncating(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=0~127@40,threshold=0~127@40", max_frames=100)
    with pytest.raises(BoardError) as excinfo:
        board.resolve(rack)
    message = str(excinfo.value)
    # The real count and the contributing axes must both be visible.
    assert "1600" in message
    assert "eq.master=40" in message
    assert "truncate" in message


def test_frame_count_does_not_build_frames(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=0~127@40,threshold=0~127@40", max_frames=100)
    assert board.frame_count(rack) == 1600


def test_default_cap_is_applied(rack: Rack) -> None:
    assert Board.from_chain("b", "eq:master=1").max_frames == DEFAULT_MAX_FRAMES


def test_out_of_range_value_is_refused_at_resolve(rack: Rack) -> None:
    with pytest.raises(KnobRangeError):
        Board.from_chain("b", "eq:master=200").resolve(rack)


def test_swept_values_are_range_checked_too(rack: Rack) -> None:
    with pytest.raises(KnobRangeError):
        Board.from_chain("b", "eq:master=0~200@3").resolve(rack)


def test_unknown_pedal_is_reported_with_the_rack_contents(rack: Rack) -> None:
    with pytest.raises(PedalError, match="no pedal named"):
        Board.from_chain("b", "chorus:1.0").resolve(rack)


def test_too_many_positional_arguments_are_refused(rack: Rack) -> None:
    with pytest.raises(PedalError, match="positional"):
        Board.from_chain("b", "scale:1.0,2.0").resolve(rack)


def test_unknown_knob_is_refused(rack: Rack) -> None:
    with pytest.raises(PedalError, match="has no knob"):
        Board.from_chain("b", "eq:wobble=1").resolve(rack)


def test_knob_set_twice_is_refused(rack: Rack) -> None:
    with pytest.raises(PedalError, match="both positionally and by name"):
        Board.from_chain("b", "eq:100,master=64").resolve(rack)


def test_mutating_reports_only_mutating_pedals(rack: Rack) -> None:
    board = Board.from_chain("b", "eq:master=1/germinate")
    assert [p.name for p in board.mutating(rack)] == ["germinate"]
    assert Board.from_chain("b", "eq:master=1").mutating(rack) == []


def test_pedals_are_independent_of_each_other(rack: Rack) -> None:
    # A board's meaning must not depend on evaluation order, so no pedal sees
    # what another set.
    forward = Board.from_chain("b", "eq:master=100/scale:1.5").resolve(rack)[0]
    reverse = Board.from_chain("b", "scale:1.5/eq:master=100").resolve(rack)[0]
    assert forward.values["eq"] == reverse.values["eq"]
    assert forward.values["scale"] == reverse.values["scale"]


def test_board_dict_round_trip() -> None:
    board = Board.from_chain("b", "eq:master=0~127@4", doc="d", max_frames=10)
    again = Board.from_dict(board.to_dict())
    assert again.render_chain() == board.render_chain()
    assert again.max_frames == 10
    assert again.doc == "d"


def test_board_from_dict_requires_a_chain() -> None:
    with pytest.raises(BoardError, match="no 'chain'"):
        Board.from_dict({"name": "b"})


def test_zero_knob_pedal_resolves(rack: Rack) -> None:
    frames = Board.from_chain("b", "germinate").resolve(rack)
    assert frames[0].values["germinate"] == {}


def test_flat_namespaces_by_pedal(rack: Rack) -> None:
    frame = Board.from_chain("b", "eq:master=100/scale:1.5").resolve(rack)[0]
    assert frame.flat()["eq.master"] == 100
    assert frame.flat()["scale.factor"] == 1.5


def test_same_pedal_twice_collapses_to_one_block(rack: Rack) -> None:
    # Frame values are keyed by pedal name, so repeating a pedal is last-wins
    # rather than silently producing two conflicting blocks.
    frame = Board.from_chain("b", "eq:master=10/eq:master=20").resolve(rack)[0]
    assert frame.values["eq"]["master"] == 20


def test_empty_rack_reports_clearly() -> None:
    with pytest.raises(PedalError):
        Board.from_chain("b", "eq:master=1").resolve(Rack())


def test_pedal_render_marks_mutation(rack: Rack) -> None:
    assert "read-only" in rack.get("eq").render()
    assert "mutates" in rack.get("germinate").render()


def test_rack_merge_prefixes_and_detects_collisions(rack: Rack) -> None:
    other = Rack()
    other.add(Pedal(name="eq", knobs=()))
    merged = Rack()
    merged.merge(rack)
    merged.merge(other, prefix="other_")
    assert "eq" in merged.pedals
    assert "other_eq" in merged.pedals
    with pytest.raises(PedalError, match="collision"):
        merged.merge(other, prefix="other_")
