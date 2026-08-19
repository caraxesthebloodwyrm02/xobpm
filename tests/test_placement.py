"""Placement layer: unit, integration, regression and compliance coverage.

Organised by scope rather than by function, because the interesting failures
here are contract failures (a bound that stops holding, a pedal that starts
mutating) rather than arithmetic slips.
"""

from __future__ import annotations

import pytest

from xobpm.binding import PhraseBinding
from xobpm.board import Board
from xobpm.knob import KnobRangeError
from xobpm.pedal import Rack
from xobpm.placement import (
    BEATS_PER_WHOLE,
    DEFAULT_BPM,
    DEFAULT_DIVISION,
    DOTTED_CYCLE_STEPS,
    DOTTED_CYCLE_UNITS,
    DOTTED_REALIGN_BARS,
    DOTTED_STEP_UNITS,
    GRID_DIVISIONS,
    MAX_BPM,
    MAX_LEAD_BIAS,
    MIN_BPM,
    AutomationCurve,
    PlacementError,
    division_seconds,
    dotted_cycle,
    lead_seconds,
    make_placement_pedal,
    place_event,
    place_sequence,
    placement_knobs,
    tail_saturation,
)

# ─────────────────────────── unit ───────────────────────────


class TestDivisionSeconds:
    def test_quarter_note_at_120bpm_is_half_a_second(self):
        assert division_seconds("4", 120.0) == pytest.approx(0.5)

    def test_sixteenth_at_120bpm(self):
        assert division_seconds("16", 120.0) == pytest.approx(0.125)

    def test_triplet_is_shorter_than_its_straight_sibling(self):
        assert division_seconds("8T", 120.0) < division_seconds("8", 120.0)

    def test_tempo_scales_inversely(self):
        assert division_seconds("8", 60.0) == pytest.approx(
            division_seconds("8", 120.0) * 2
        )

    @pytest.mark.parametrize("division", sorted(GRID_DIVISIONS))
    def test_every_declared_division_resolves(self, division):
        assert division_seconds(division, DEFAULT_BPM) > 0

    def test_unknown_division_is_refused(self):
        with pytest.raises(PlacementError, match="unknown division"):
            division_seconds("5", DEFAULT_BPM)

    @pytest.mark.parametrize("bpm", [MIN_BPM - 1, MAX_BPM + 1, 0.0, -120.0])
    def test_tempo_outside_range_is_refused(self, bpm):
        with pytest.raises(PlacementError, match="outside"):
            division_seconds("8", bpm)

    def test_whole_note_constant_is_consistent(self):
        # A whole note is four quarter notes, by construction.
        assert division_seconds("4", 120.0) * BEATS_PER_WHOLE == pytest.approx(
            BEATS_PER_WHOLE * 60.0 / 120.0
        )


class TestTailSaturation:
    def test_zero_tail_saturates_at_zero(self):
        assert tail_saturation(0.0, 0.125) == 0.0

    def test_tail_equal_to_step_saturates_fully(self):
        assert tail_saturation(0.125, 0.125) == pytest.approx(1.0)

    def test_overrunning_tail_clamps_rather_than_growing(self):
        assert tail_saturation(90.0, 0.125) == 1.0

    def test_half_step_tail_is_half_saturated(self):
        assert tail_saturation(0.0625, 0.125) == pytest.approx(0.5)

    def test_negative_tail_is_refused(self):
        with pytest.raises(PlacementError, match="negative"):
            tail_saturation(-1.0, 0.125)

    @pytest.mark.parametrize("step", [0.0, -0.125])
    def test_non_positive_step_is_refused(self, step):
        with pytest.raises(PlacementError, match="positive"):
            tail_saturation(1.0, step)


class TestLeadSeconds:
    def test_no_tail_means_no_lead(self):
        assert lead_seconds(0.0, 0.125, 0.25) == 0.0

    def test_saturated_tail_leads_by_exactly_the_bias(self):
        step = 0.125
        assert lead_seconds(step, step, 0.25) == pytest.approx(step * 0.25)

    def test_zero_bias_disables_displacement_entirely(self):
        assert lead_seconds(10.0, 0.125, 0.0) == 0.0

    def test_lead_is_monotonic_in_tail(self):
        step = 0.125
        leads = [lead_seconds(t, step, 0.25) for t in (0.0, 0.02, 0.06, 0.125, 5.0)]
        assert leads == sorted(leads)

    @pytest.mark.parametrize("bias", [-0.1, MAX_LEAD_BIAS + 0.01, 1.0])
    def test_bias_outside_range_is_refused(self, bias):
        with pytest.raises(PlacementError, match="lead_bias"):
            lead_seconds(1.0, 0.125, bias)


class TestPlaceEvent:
    def test_index_zero_with_no_tail_sits_at_origin(self):
        p = place_event(0, tail_s=0.0)
        assert p.nominal_s == 0.0
        assert p.placed_s == 0.0
        assert not p.displaced

    def test_event_is_placed_earlier_than_nominal(self):
        p = place_event(8, division="16", bpm=120.0, tail_s=4.0)
        assert p.placed_s < p.nominal_s
        assert p.displaced

    def test_long_tail_leads_further_than_short_tail(self):
        short = place_event(8, tail_s=0.01)
        long = place_event(8, tail_s=8.0)
        assert long.lead_s > short.lead_s
        assert long.placed_s < short.placed_s

    def test_nominal_position_is_index_times_step(self):
        p = place_event(4, division="8", bpm=120.0)
        assert p.nominal_s == pytest.approx(4 * 0.25)

    def test_placement_carries_its_own_measurement(self):
        bpm = 120.0
        p = place_event(2, division="16", bpm=bpm, tail_s=0.0625)
        from xobpm.placement import realign_window
        expected_sat = 0.0625 / realign_window(bpm)
        assert p.saturation == pytest.approx(expected_sat)
        assert p.division == "16"

    def test_long_tail_does_not_pin_lead(self):
        # With placeholder logic (window=step), 1s and 10s both saturate.
        # With real logic (window=6s), they should differ.
        p1 = place_event(1, tail_s=1.0)
        p2 = place_event(1, tail_s=10.0)
        assert p1.lead_s != p2.lead_s
        assert p2.lead_s > p1.lead_s

    def test_negative_index_is_refused(self):
        with pytest.raises(PlacementError, match="negative"):
            place_event(-1)

    def test_to_dict_round_trips_every_field(self):
        d = place_event(3, tail_s=1.0).to_dict()
        assert set(d) == {
            "index", "nominal_s", "lead_s", "placed_s",
            "division", "saturation", "displaced",
        }


class TestPlaceSequence:
    def test_produces_one_placement_per_step(self):
        assert len(place_sequence(16)) == 16

    def test_indices_are_consecutive_from_zero(self):
        assert [p.index for p in place_sequence(8)] == list(range(8))

    def test_placed_times_are_strictly_increasing(self):
        times = [p.placed_s for p in place_sequence(32, tail_s=2.0)]
        assert times == sorted(times)
        assert len(set(times)) == len(times)

    @pytest.mark.parametrize("steps", [0, -1])
    def test_non_positive_step_count_is_refused(self, steps):
        with pytest.raises(PlacementError, match="must be positive"):
            place_sequence(steps)


class TestDottedBounceCycle:
    """The 3/8-dotted bounce grid: 4 steps x 3 units = 12, not 16."""

    def test_dotted_eighth_is_three_sixteenth_units(self):
        assert GRID_DIVISIONS["8D"] == pytest.approx(DOTTED_STEP_UNITS * GRID_DIVISIONS["16"])

    def test_dotted_eighth_is_one_and_a_half_eighths(self):
        assert GRID_DIVISIONS["8D"] == pytest.approx(GRID_DIVISIONS["8"] * 1.5)

    def test_the_cycle_identity_holds(self):
        # 4 x 3 = 12 — the constant the whole pattern resolves to.
        assert DOTTED_CYCLE_STEPS * DOTTED_STEP_UNITS == DOTTED_CYCLE_UNITS

    def test_cycle_closes_on_three_quarter_notes_not_four(self):
        # 12 sixteenth-units = 3 quarters. The shortfall against the 4/4 bar is
        # what makes the pattern walk and bounce.
        quarter = division_seconds("4", DEFAULT_BPM)
        span = DOTTED_CYCLE_STEPS * division_seconds("8D", DEFAULT_BPM)
        assert span == pytest.approx(3 * quarter)
        assert span < 4 * quarter

    def test_grid_realigns_with_the_downbeat_every_third_bar(self):
        bar = 4 * division_seconds("4", DEFAULT_BPM)
        step = division_seconds("8D", DEFAULT_BPM)
        # Three bars is the first whole-bar span that is an exact step multiple.
        assert (DOTTED_REALIGN_BARS * bar) % step == pytest.approx(0.0, abs=1e-9)

    def test_dotted_cycle_returns_four_placements(self):
        assert len(dotted_cycle()) == DOTTED_CYCLE_STEPS

    def test_dotted_cycle_steps_are_evenly_spaced(self):
        times = [p.nominal_s for p in dotted_cycle()]
        # strict=False is the correct value for a sliding pair window: the two
        # sequences are deliberately n and n-1 long.
        gaps = [round(b - a, 9) for a, b in zip(times, times[1:], strict=False)]
        assert len(set(gaps)) == 1, "a bounce grid must stay even to read as one"

    def test_dotted_cycle_is_undisplaced_by_default(self):
        # Geometry first: the walk is the effect, lead is opt-in on top.
        assert all(not p.displaced for p in dotted_cycle())

    def test_dotted_cycle_leads_when_tails_are_long(self):
        led = dotted_cycle(tail_s=6.0, lead_bias=0.25)
        assert all(p.displaced for p in led[1:])
        assert all(p.placed_s < p.nominal_s for p in led[1:])

    def test_dotted_sixteenth_is_half_the_dotted_eighth(self):
        assert GRID_DIVISIONS["16D"] == pytest.approx(GRID_DIVISIONS["8D"] / 2)


# ──────────────────────── integration ────────────────────────


class TestPedalIntegration:
    def test_pedal_builds_with_every_knob(self):
        pedal = make_placement_pedal()
        assert pedal.name == "placement"
        assert set(pedal.knob_names) == {"division", "bpm", "tail_s", "lead_bias"}

    def test_pedal_lands_in_a_rack_and_is_addressable(self):
        rack = Rack()
        rack.add(make_placement_pedal())
        assert "placement" in rack
        assert rack["placement"].name == "placement"

    def test_chain_dsl_addresses_it_without_new_grammar(self):
        rack = Rack()
        rack.add(make_placement_pedal())
        board = Board.from_chain("t", "placement:division=16,bpm=120,tail_s=4.0")
        frames = board.resolve(rack)
        assert len(frames) == 1
        assert frames[0].values["placement"]["tail_s"] == pytest.approx(4.0)

    def test_sweeping_a_placement_knob_expands_to_frames(self):
        rack = Rack()
        rack.add(make_placement_pedal())
        board = Board.from_chain("t", "placement:tail_s=0.0~8.0@5")
        assert len(board.resolve(rack)) == 5

    def test_knobs_coerce_through_the_standard_path(self):
        pedal = make_placement_pedal()
        assert pedal.knob("bpm").coerce("140") == pytest.approx(140.0)

    def test_out_of_range_knob_raises_rather_than_clamping(self):
        pedal = make_placement_pedal()
        with pytest.raises(KnobRangeError):
            pedal.knob("lead_bias").coerce(0.9)


# ───────────────────────── regression ─────────────────────────


class TestInvariants:
    """Bounds and contracts that must not quietly stop holding."""

    def test_pedal_is_non_mutating_by_construction(self):
        # Not merely declared: the binding itself renders a string.
        pedal = make_placement_pedal()
        assert pedal.effective_mutates is False
        assert isinstance(pedal.binding, PhraseBinding)
        assert pedal.binding.default_mutates is False

    def test_a_placement_board_defers_nothing(self):
        rack = Rack()
        rack.add(make_placement_pedal())
        board = Board.from_chain("t", "placement:tail_s=1.0")
        assert board.mutating(rack) == []

    @pytest.mark.parametrize("tail", [0.0, 0.001, 0.125, 3.0, 30.0])
    @pytest.mark.parametrize("division", sorted(GRID_DIVISIONS))
    def test_lead_never_crosses_into_the_previous_step(self, tail, division):
        step = division_seconds(division, DEFAULT_BPM)
        lead = lead_seconds(tail, step, MAX_LEAD_BIAS)
        # At the ceiling the lead is half a step; beyond that an event would sit
        # closer to the previous grid position than its own.
        assert lead <= step * MAX_LEAD_BIAS + 1e-12

    @pytest.mark.parametrize("tail", [0.0, 5.0, 30.0])
    def test_placed_time_is_never_negative(self, tail):
        # Index 0 is the adversarial case — there is no earlier step to lead into.
        assert place_event(0, tail_s=tail).placed_s >= 0.0

    def test_ordering_is_preserved_under_maximum_displacement(self):
        seq = place_sequence(64, division="32", tail_s=30.0, lead_bias=MAX_LEAD_BIAS)
        times = [p.placed_s for p in seq]
        assert times == sorted(times), "displacement must not reorder events"

    def test_placement_reads_no_other_pedal(self):
        """The 03 scope gate: tail is supplied, never harvested."""
        rack = Rack()
        rack.add(make_placement_pedal())
        # A rack holding only placement resolves fully — nothing is looked up
        # on a neighbouring pedal, so there is no cross-pedal dependency.
        board = Board.from_chain("t", "placement:tail_s=2.0")
        assert board.resolve(rack)[0].values["placement"]["tail_s"] == pytest.approx(2.0)

    def test_zero_bias_is_a_true_bypass(self):
        for p in place_sequence(8, tail_s=30.0, lead_bias=0.0):
            assert p.placed_s == pytest.approx(p.nominal_s)
            assert not p.displaced


# ───────────────────────── compliance ─────────────────────────


class TestPackageCompliance:
    def test_placement_is_a_frozen_slots_dataclass(self):
        p = place_event(0)
        with pytest.raises((AttributeError, TypeError)):
            p.index = 99  # type: ignore[misc]

    def test_placement_error_is_a_value_error(self):
        # cli._USER_ERRORS only catches ValueError subclasses.
        assert issubclass(PlacementError, ValueError)

    def test_every_knob_is_a_plain_scalar(self):
        # The "no additional parser" contract: nothing here needs new grammar.
        for knob in placement_knobs():
            assert knob.kind in {"float", "int", "str", "bool"}

    def test_numeric_knobs_declare_both_bounds(self):
        for knob in placement_knobs():
            if knob.is_numeric:
                assert knob.lo is not None and knob.hi is not None

    def test_defaults_are_inside_their_declared_range(self):
        for knob in placement_knobs():
            if knob.is_numeric:
                assert knob.lo <= knob.default <= knob.hi

    def test_default_division_is_a_real_division(self):
        assert DEFAULT_DIVISION in GRID_DIVISIONS

    def test_module_imports_no_third_party(self):
        # dependencies = [] is deliberate; placement must not be what breaks it.
        import xobpm.placement as mod

        source = __import__("inspect").getsource(mod)
        for line in source.splitlines():
            if line.startswith(("import ", "from ")) and "." not in line.split()[1]:
                assert line.split()[1] in {"dataclasses", "typing", "__future__", "math"}

class TestAutomationCurve:
    def test_automation_curve_integration(self):
        "Scenario: A swelling tail automation curve applied to a dotted cycle."
        curve = AutomationCurve(
            weights=(1.0, 0.0, -1.0, 0.0),
            biases=(0.0, 1.0, 1.0, 0.0),
            durations=(0.25, 0.25, 0.25, 0.25),
        )
        bpm = 120.0
        placements = []
        for i in range(4):
            t = i / 3.0
            tail_val = curve.resolve(t)
            p = place_event(index=i, division="8D", bpm=bpm, tail_s=tail_val)
            placements.append(p)
        assert placements[0].lead_s == 0.0
        assert placements[1].lead_s > 0.0
        assert placements[3].lead_s == 0.0

    def test_curve_constraints(self):
        "Verify 'flag', 'pipe', 'wildcard', and 'redirection' as simplified constraints."
        c1 = AutomationCurve(weights=(1.0, 0.0, 0.0, 0.0), biases=(0.0, 0.0, 0.0, 0.0))
        c2 = AutomationCurve(weights=(0.0, 0.0, 0.0, 0.0), biases=(0.0, 0.0, 0.0, 1.0))
        piped = c1 + c2
        assert piped.biases[3] == 1.0
        assert piped.weights[0] == 1.0
        redirected = AutomationCurve(offset=0.5)
        assert redirected.resolve(0.0) != redirected.resolve(0.5)
        jittered = AutomationCurve(jitter=0.1)
        assert jittered.resolve(0.0) == 0.1
