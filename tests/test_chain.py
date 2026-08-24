"""The chain DSL: parsing, sweep recognition, and every failure mode."""

from __future__ import annotations

import pytest

from xobpm.chain import (
    ChainError,
    parse_chain,
    parse_step,
    parse_value,
    render_chain,
    split_args,
)
from xobpm.sweep import ExpSweep, LinearSweep, SetSweep, WaveSweep


def test_bare_pedal_has_no_arguments() -> None:
    step = parse_step("initiate")
    assert step.pedal == "initiate"
    assert step.positional == ()
    assert step.named == {}


def test_positional_arguments_in_order() -> None:
    step = parse_step("clamp:0.0,5.0")
    assert step.pedal == "clamp"
    assert step.positional == ("0.0", "5.0")


def test_named_arguments() -> None:
    step = parse_step("eq:master=127,threshold=64")
    assert step.named == {"master": "127", "threshold": "64"}
    assert step.positional == ()


def test_prefixed_named_arguments_strip_dashes() -> None:
    step = parse_step("eq:--master=127,-threshold=64")
    assert step.named == {"master": "127", "threshold": "64"}
    assert step.positional == ()


def test_linear_sweep_with_and_without_point_count() -> None:
    assert parse_value("0.5~2.0@4") == LinearSweep(lo=0.5, hi=2.0, n=4)
    # No @n falls back to the documented default rather than guessing per-call.
    assert parse_value("0.5~2.0").n == 5


def test_exp_sweep_with_and_without_point_count() -> None:
    assert parse_value("20^20000@8") == ExpSweep(lo=20.0, hi=20000.0, n=8)
    assert parse_value("800^20000").n == 5


def test_set_sweep_preserves_written_order() -> None:
    # 0.9|0.1 expresses a priority, so it is not sorted.
    assert parse_value("0.9|0.1|0.5") == SetSweep(items=("0.9", "0.1", "0.5"))


def test_wave_sweep() -> None:
    assert parse_value("sin(0.3,0.8)@16") == WaveSweep(shape="sin", lo=0.3, hi=0.8, n=16)
    assert parse_value("tri(0,1)@4").shape == "tri"


def test_split_args_is_paren_aware() -> None:
    # The comma inside sin(...) is not an argument separator.
    assert split_args("sin(0.3,0.8)@16,2.0") == ["sin(0.3,0.8)@16", "2.0"]
    assert split_args("0.0,5.0") == ["0.0", "5.0"]
    assert split_args("lone") == ["lone"]


def test_wave_sweep_survives_being_an_argument() -> None:
    step = parse_step("clamp:sin(0,1)@4,5.0")
    assert isinstance(step.positional[0], WaveSweep)
    assert step.positional[1] == "5.0"


def test_full_chain() -> None:
    steps = parse_chain("eq:master=127/scale:1.5/tron_health")
    assert [s.pedal for s in steps] == ["eq", "scale", "tron_health"]


@pytest.mark.parametrize(
    "text",
    [
        "initiate/scale:1.5/complete",
        "eq:master=127,threshold=64",
        "scale:0.5~2@4",
        "filter:0.1|0.5|0.9",
        "gain:sin(0.3,0.8)@16",
    ],
)
def test_normalised_chains_round_trip_exactly(text: str) -> None:
    assert render_chain(parse_chain(text)) == text


@pytest.mark.parametrize(
    ("written", "normalised"),
    [
        ("scale:0.5~2.0@4", "scale:0.5~2@4"),
        ("gain:sin(0.0,1.0)@8", "gain:sin(0,1)@8"),
    ],
)
def test_render_normalises_integral_bounds(written: str, normalised: str) -> None:
    # Endpoints are stored as floats, so 2.0 renders as 2. That is a
    # normalisation, not a loss: reparsing yields an identical sweep.
    assert render_chain(parse_chain(written)) == normalised
    assert parse_chain(written) == parse_chain(normalised)


@pytest.mark.parametrize(
    "text",
    [
        "scale:0.5~2.0@4",
        "gain:sin(0.0,1.0)@8",
        "eq:master=127,threshold=64",
        "filter:0.1|0.5|0.9",
    ],
)
def test_rendering_is_idempotent(text: str) -> None:
    # The property a stored rig depends on: saving and loading repeatedly must
    # not keep rewriting the file.
    once = render_chain(parse_chain(text))
    twice = render_chain(parse_chain(once))
    assert once == twice


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "  ",
        "scale:",
        "scale:1.5,,2.0",
        "bad name:1",
        "scale:1.5/",
        "/scale:1.5",
        "scale:0.5~",
        "scale:~2.0",
        "scale:1.5@4",
        "scale:sin(0.3)@4",
        "scale:sin(0.3,0.8@4",
        "scale:0.1|",
        "scale:|0.1",
    ],
)
def test_malformed_input_raises_chain_error(bad: str) -> None:
    with pytest.raises(ChainError):
        parse_chain(bad)


def test_duplicate_named_knob_is_rejected() -> None:
    with pytest.raises(ChainError, match="set twice"):
        parse_step("eq:master=1,master=2")


def test_positional_after_named_is_rejected() -> None:
    with pytest.raises(ChainError, match="after a named one"):
        parse_step("clamp:min_val=0,5.0")


def test_unbalanced_parens_are_reported() -> None:
    with pytest.raises(ChainError, match="unbalanced"):
        split_args("sin(0.3,0.8")
    with pytest.raises(ChainError, match="unbalanced"):
        split_args("sin0.3,0.8)")


def test_scalars_stay_strings_so_the_parser_needs_no_pedal_knowledge() -> None:
    step = parse_step("scale:1.5")
    assert step.positional == ("1.5",)


def test_negative_float_linear_sweep():
    sweep = parse_value("-2.5~0.0@8")
    assert isinstance(sweep, LinearSweep)
    assert sweep.lo == -2.5
    assert sweep.hi == 0.0
    assert sweep.n == 8


def test_negative_solar_elevation_step():
    step = parse_step("thermal_washout:solar_elevation=-2.5~0.0@8,washout_active=true")
    assert step.pedal == "thermal_washout"
    assert isinstance(step.named["solar_elevation"], LinearSweep)
    assert step.named["washout_active"] == "true"

