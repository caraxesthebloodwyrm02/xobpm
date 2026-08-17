"""Knob casting, range policy, and serialization round-trips."""

from __future__ import annotations

import pytest

from xobpm.knob import Knob, KnobError, KnobRangeError, KnobTypeError


def test_cast_by_kind() -> None:
    cases = [
        (Knob(name="a", kind="float"), "1.5", 1.5),
        (Knob(name="a", kind="int"), "7", 7),
        (Knob(name="a", kind="int"), " 7 ", 7),
        (Knob(name="a", kind="str"), 7, "7"),
        (Knob(name="a", kind="bool"), "on", True),
        (Knob(name="a", kind="bool"), "0", False),
        (Knob(name="a", kind="bool"), "", False),
    ]
    for knob, raw, want in cases:
        assert knob.coerce(raw) == want, f"{knob.kind} {raw!r}"


def test_bool_spellings_match_the_workspace_idiom() -> None:
    # Mirrors MANGROVE_APPARAT_DEBUG's accepted set, so a harvested env knob
    # round-trips unchanged.
    knob = Knob(name="debug", kind="bool")
    for text in ("1", "true", "TRUE", "yes", "on"):
        assert knob.coerce(text) is True, text
    for text in ("0", "false", "no", "off"):
        assert knob.coerce(text) is False, text


def test_bool_is_rejected_for_numeric_kinds() -> None:
    # bool is an int subclass; accepting it would make `gain:true` mean 1.0.
    with pytest.raises(KnobTypeError):
        Knob(name="gain", kind="float").coerce(True)


def test_cast_failure_names_the_knob() -> None:
    with pytest.raises(KnobTypeError) as excinfo:
        Knob(name="factor", kind="float").coerce("wobble")
    assert "factor" in str(excinfo.value)


def test_range_is_strict_not_clamping() -> None:
    knob = Knob(name="master", kind="int", lo=0, hi=127)
    assert knob.coerce(127) == 127
    # A typo of 1270 for 127 must surface, not be silently absorbed.
    with pytest.raises(KnobRangeError):
        knob.coerce(1270)
    with pytest.raises(KnobRangeError):
        knob.coerce(-1)


def test_clamp_is_the_opt_in_knob_stop() -> None:
    knob = Knob(name="master", kind="int", lo=0, hi=127)
    assert knob.clamp(1270) == 127
    assert knob.clamp(-5) == 0
    assert knob.clamp(64) == 64


def test_unbounded_numeric_accepts_anything_castable() -> None:
    knob = Knob(name="free", kind="float")
    assert knob.coerce(-1e9) == -1e9


def test_construction_rejects_incoherent_knobs() -> None:
    with pytest.raises(KnobError):
        Knob(name="", kind="float")
    with pytest.raises(KnobError):
        Knob(name="a", kind="complex")  # type: ignore[arg-type]
    with pytest.raises(KnobError):
        Knob(name="a", kind="str", lo=0)
    with pytest.raises(KnobError):
        Knob(name="a", kind="int", lo=10, hi=1)


def test_dict_round_trip() -> None:
    knob = Knob(name="master", kind="int", lo=0, hi=127, default=127, unit="0..127", doc="gain")
    assert Knob.from_dict(knob.to_dict()) == knob


def test_to_dict_omits_empty_fields() -> None:
    assert Knob(name="a", kind="str").to_dict() == {"name": "a", "kind": "str"}


def test_resolved_default_is_range_checked() -> None:
    assert Knob(name="a", kind="int", lo=0, hi=10, default="5").resolved_default() == 5
    assert Knob(name="a", kind="int").resolved_default() is None
    with pytest.raises(KnobRangeError):
        Knob(name="a", kind="int", lo=0, hi=10, default=99).resolved_default()


def test_render_is_readable() -> None:
    knob = Knob(name="master", kind="int", lo=0, hi=127, default=127, unit="0..127")
    rendered = knob.render()
    assert "master" in rendered
    assert "0..127" in rendered
    assert "127" in rendered
