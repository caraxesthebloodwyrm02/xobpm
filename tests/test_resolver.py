"""Unit tests for xobpm Semantic Intent Resolver & Parameter Mapping Engine."""

from __future__ import annotations

import json

import pytest

from xobpm import (
    HttpRequest,
    IntentResolutionPlan,
    ResolverError,
    XobpmApiServer,
    XobpmMcpServer,
    resolve_intent,
)
from xobpm.cli import main


class TestIntentResolver:
    """Validates semantic intent resolution and parameter modulation mapping."""

    def test_resolve_reverb_space_prompt(self) -> None:
        plan = resolve_intent("tweak the @reverb and get some space")
        assert isinstance(plan, IntentResolutionPlan)
        assert "reverb_shimmer" in plan.target_pedals
        assert "reverb_shimmer" in plan.modulations
        assert plan.modulations["reverb_shimmer"]["wet_dry"] >= 0.30
        assert plan.modulations["reverb_shimmer"]["decay"] >= 2.0
        assert plan.mutates is False
        assert plan.verdict == "APPROVED"
        assert len(plan.frames_preview) == 1
        assert "reverb_shimmer" in plan.frames_preview[0]["values"]

    def test_resolve_filter_warmth_prompt(self) -> None:
        plan = resolve_intent("warm up the sound with @filter")
        assert "series_filter" in plan.target_pedals
        assert "lpf_cutoff" in plan.modulations["series_filter"]
        assert plan.modulations["series_filter"]["lpf_cutoff"] <= 8000.0

    def test_resolve_multi_pedal_prompt(self) -> None:
        plan = resolve_intent("cut low end with @filter and add @reverb space with @delay echo")
        assert "series_filter" in plan.target_pedals
        assert "reverb_shimmer" in plan.target_pedals
        assert "ping_pong_delay" in plan.target_pedals
        assert "/" in plan.chain_dsl

    def test_resolve_explicit_knob_assignment(self) -> None:
        plan = resolve_intent("set @reverb decay=4.5s and wet_dry=0.60")
        assert plan.modulations["reverb_shimmer"]["decay"] == 4.5
        assert plan.modulations["reverb_shimmer"]["wet_dry"] == 0.60

    def test_resolve_bounds_clamping(self) -> None:
        # spatial max radius is 10000.0m
        plan = resolve_intent("expand @spatial radius=50000m")
        assert plan.modulations["spatial"]["radius"] == 10000.0

    def test_empty_prompt_raises(self) -> None:
        with pytest.raises(ResolverError, match="Prompt cannot be empty"):
            resolve_intent("   ")

    def test_format_plan_preview(self) -> None:
        plan = resolve_intent("tweak @reverb space")
        preview = plan.format_plan_preview()
        assert "xobpm INTENT RESOLUTION" in preview
        assert "reverb_shimmer" in preview
        assert "APPROVED" in preview

    def test_plan_to_dict_serialization(self) -> None:
        plan = resolve_intent("tweak @reverb space")
        data = plan.to_dict()
        assert data["raw_prompt"] == "tweak @reverb space"
        assert data["verdict"] == "APPROVED"
        assert data["mutates"] is False
        assert "frames_preview" in data


class TestCliIntentResolver:
    """Validates xobpm CLI integration of the resolve subcommand."""

    def test_cli_resolve_human(self, capsys: pytest.CaptureFixture) -> None:
        code = main(["resolve", "tweak the @reverb and get some space"])
        assert code == 0
        captured = capsys.readouterr()
        assert "xobpm INTENT RESOLUTION" in captured.out
        assert "reverb_shimmer" in captured.out

    def test_cli_resolve_json(self, capsys: pytest.CaptureFixture) -> None:
        code = main(["resolve", "tweak the @reverb and get some space", "--json"])
        assert code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["verdict"] == "APPROVED"
        assert "reverb_shimmer" in data["target_pedals"]

    def test_cli_resolve_execute(self, capsys: pytest.CaptureFixture) -> None:
        code = main(["resolve", "tweak the @reverb and get some space", "--execute"])
        assert code == 0
        captured = capsys.readouterr()
        assert "[reverb_shimmer]" in captured.out


class TestMcpIntentResolver:
    """Validates MCP protocol integration of the xobpm_resolve_intent tool."""

    def test_mcp_tool_definition_exists(self) -> None:
        server = XobpmMcpServer()
        tools = server.get_tool_definitions()
        names = [t["name"] for t in tools]
        assert "xobpm_resolve_intent" in names

    def test_mcp_tool_call_resolution(self) -> None:
        server = XobpmMcpServer()
        res = server.handle_tool_call(
            "xobpm_resolve_intent",
            {"prompt": "tweak the @reverb and get some space"},
        )
        assert res["verdict"] == "APPROVED"
        assert "reverb_shimmer" in res["target_pedals"]
        assert "wet_dry" in res["modulations"]["reverb_shimmer"]


class TestApiIntentResolver:
    """Validates REST API endpoint POST /api/intent/resolve."""

    @pytest.mark.asyncio
    async def test_api_resolve_intent_success(self) -> None:
        server = XobpmApiServer()
        req = HttpRequest(
            method="POST",
            path="/api/intent/resolve",
            query={},
            headers={"content-type": "application/json"},
            body=json.dumps({"prompt": "tweak the @reverb and get some space"}).encode("utf-8"),
        )
        resp = await server.handle_resolve_intent(req)
        assert resp.status == 200
        data = json.loads(resp.body.decode("utf-8"))
        assert data["verdict"] == "APPROVED"
        assert "reverb_shimmer" in data["target_pedals"]

    @pytest.mark.asyncio
    async def test_api_resolve_intent_missing_prompt(self) -> None:
        server = XobpmApiServer()
        req = HttpRequest(
            method="POST",
            path="/api/intent/resolve",
            query={},
            headers={"content-type": "application/json"},
            body=json.dumps({}).encode("utf-8"),
        )
        resp = await server.handle_resolve_intent(req)
        assert resp.status == 400
        data = json.loads(resp.body.decode("utf-8"))
        assert "missing required 'prompt'" in data["error"]


class TestKnobResponseClassification:
    """Blend knobs refuse saturation; threshold knobs clamp and say so.

    The same input 99.0 is destructive on wet_dry (100% wet — the signal stops
    referencing its own input) and correct on hpf_cutoff (a 99 Hz low cut,
    inside the 80-250 Hz band SEMANTIC_RULES already uses). A single
    refuse-or-clamp rule cannot tell those apart, so the resolver classifies
    the knob before deciding.

    knob.py:8-10 is the policy these tests enforce: Knob.clamp is the opt-in
    knob-stop "used for sweep endpoints and harvested defaults, never for
    operator input."
    """

    def test_saturating_blend_knob_is_refused_not_clamped(self) -> None:
        # "space" contributes decay/shimmer/wet_dry; the explicit wet_dry
        # overrides the rule value and is then out of range.
        plan = resolve_intent("add @reverb space with wet_dry=99.0")
        mods = plan.modulations["reverb_shimmer"]

        # The hazard value is not applied at all — not clamped to 1.0.
        assert "wet_dry" not in mods
        # The rest of the pedal survives; refusal is per-knob, not per-pedal.
        assert "decay" in mods
        assert "shimmer" in mods

        assert plan.verdict == "HITL_REQUIRED"
        assert any("wet_dry" in r and "NOT APPLIED" in r for r in plan.reasons), plan.reasons

    def test_all_knobs_refused_raises_naming_the_knob(self) -> None:
        # Nothing survives, so resolve() cannot return a plan. The error must
        # still say which knob and why, rather than the generic fallback.
        with pytest.raises(ResolverError) as excinfo:
            resolve_intent("set @reverb wet_dry=99.0")
        message = str(excinfo.value)
        assert "wet_dry" in message, message
        assert "99" in message, message

    def test_threshold_knob_still_clamps_but_reports(self) -> None:
        # radius is a threshold knob: 10000.0 is still a meaningful radius,
        # so clamping stays correct. What changes is that it stops being silent.
        plan = resolve_intent("expand @spatial radius=50000m")
        assert plan.modulations["spatial"]["radius"] == 10000.0
        assert plan.verdict == "APPROVED"
        assert any("radius" in r and "50000" in r for r in plan.reasons), plan.reasons

    def test_in_range_blend_value_is_untouched(self) -> None:
        # Negative control: classification must not disturb valid input.
        plan = resolve_intent("set @reverb decay=4.5s and wet_dry=0.60")
        assert plan.modulations["reverb_shimmer"]["wet_dry"] == 0.60
        assert plan.modulations["reverb_shimmer"]["decay"] == 4.5
        assert plan.verdict == "APPROVED"
        assert not any("NOT APPLIED" in r for r in plan.reasons), plan.reasons

    def test_hpf_cutoff_99_is_left_alone(self) -> None:
        # Negative control, and the case the whole classification exists for:
        # 99.0 Hz is a normal low cut, so nothing should fire.
        plan = resolve_intent("set @filter hpf_cutoff=99.0")
        assert plan.modulations["series_filter"]["hpf_cutoff"] == 99.0
        assert plan.verdict == "APPROVED"
        assert not any("NOT APPLIED" in r for r in plan.reasons), plan.reasons

    def test_blend_knob_set_matches_ratio_units(self) -> None:
        """Anti-drift: the classification must track the rack it describes.

        Every blend knob on the shipped rack is spelled unit="ratio" and every
        unit="ratio" knob is a blend knob. The resolver deliberately does NOT
        branch on unit — knob.py:51 documents it as free-form and "never
        parsed" — so this asserts the agreement instead of encoding it. A new
        ratio knob added without classifying it fails here.
        """
        from xobpm.automation import build_automation_rack
        from xobpm.placement import make_placement_pedal
        from xobpm.resolver import _BLEND_KNOBS

        rack = build_automation_rack()
        rack.add(make_placement_pedal())
        ratio_knobs = {
            (pedal.name, knob.name)
            for pedal in rack
            for knob in pedal.knobs
            if knob.is_numeric and knob.unit == "ratio"
        }
        assert ratio_knobs == set(_BLEND_KNOBS), (
            f"unclassified ratio knobs: {ratio_knobs - set(_BLEND_KNOBS)}; "
            f"classified but not ratio: {set(_BLEND_KNOBS) - ratio_knobs}"
        )


class TestResolverPrecisionGaps:
    """Gaps found by the follow-on precision-refinement audit, each reproduced
    failing against the code before its fix landed.
    """

    def test_negative_in_range_explicit_value_overrides_descriptor_default(self) -> None:
        # ducking_db (ping_pong_delay, range [-36, 0]) is a threshold knob whose
        # only legal values below 0 are negative. Before the fix, the value
        # regex had no leading "-?", so "-12" never matched at all and the
        # "delay" descriptor's hardcoded default (-10.0) silently won instead.
        plan = resolve_intent("set @delay ducking_db=-12")
        assert plan.modulations["ping_pong_delay"]["ducking_db"] == -12.0

    def test_negative_explicit_value_with_no_descriptor_collision_is_read(self) -> None:
        # Isolate the parse from any SEMANTIC_RULES fallback: no descriptor
        # word in this prompt, so before the fix this knob simply vanished
        # from _extract_explicit_knobs entirely.
        from xobpm.resolver import IntentResolver

        resolver = IntentResolver()
        extracted = resolver._extract_explicit_knobs("adjust @ping_pong_delay ducking_db=-12")
        assert extracted.get("ping_pong_delay", {}).get("ducking_db") == -12

    def test_negative_out_of_range_value_still_clamps_and_reports(self) -> None:
        # solar_elevation (thermal_washout, range [-20, 10]) is a threshold
        # knob; a negative value past its own lower bound must still clamp
        # and report, exactly like the positive-overflow case already covered
        # by test_threshold_knob_still_clamps_but_reports.
        plan = resolve_intent("set @thermal solar_elevation=-45")
        assert plan.modulations["thermal_washout"]["solar_elevation"] == -20.0
        assert any("solar_elevation" in r and "-45" in r for r in plan.reasons), plan.reasons

    def test_positive_explicit_values_are_not_disturbed_by_the_sign_change(self) -> None:
        # Negative control: adding "-?" to the numeric branch must not change
        # how a positive, already-working value parses.
        plan = resolve_intent("set @reverb decay=4.5s and wet_dry=0.60")
        assert plan.modulations["reverb_shimmer"]["wet_dry"] == 0.60
        assert plan.modulations["reverb_shimmer"]["decay"] == 4.5

    def test_unknown_knob_key_is_refused_not_dropped(self) -> None:
        # Before the fix: a key absent from pedal.knob_names vanished from
        # validated/refused/clamp_reports with zero record anywhere.
        from xobpm.resolver import IntentResolver

        resolver = IntentResolver()
        validated, refused, clamp_reports = resolver._validate_and_clamp_knobs(
            "reverb_shimmer", {"wet_dry": 0.5, "not_a_real_knob": 123}
        )
        assert validated == {"wet_dry": 0.5}
        assert not clamp_reports
        assert any("not_a_real_knob" in r for r in refused), refused

    def test_blend_classification_is_scoped_by_pedal_not_bare_name(self) -> None:
        # _BLEND_KNOBS was a flat frozenset[str] keyed by bare knob name, with
        # no pedal qualification in the membership check. A knob sharing a
        # name with a real blend knob but belonging to a DIFFERENT pedal, with
        # different semantics (e.g. a harvested non-ratio "wet_dry" in dB, not
        # 0..1), would be silently misclassified as a blend knob and refuse
        # in-range values instead of clamping them.
        from xobpm.automation import build_automation_rack
        from xobpm.knob import Knob
        from xobpm.pedal import Pedal
        from xobpm.resolver import IntentResolver

        rack = build_automation_rack()
        rack.add(
            Pedal(
                name="custom_fx",
                knobs=(Knob(name="wet_dry", kind="float", lo=0.0, hi=100.0, unit="db", default=0.0),),
            )
        )
        resolver = IntentResolver(rack=rack)
        # custom_fx.wet_dry was never declared a blend knob (it isn't part of
        # the rack _BLEND_KNOBS was derived from), so an out-of-range value
        # must CLAMP like any other threshold knob. Before the fix, the flat
        # name-only membership test misclassified it by bare-name coincidence
        # and refused it instead — confirmed live: today this returns
        # ({}, ["knob wet_dry=150.0 saturated ... NOT APPLIED (blend knob)"], []).
        validated, refused, clamp_reports = resolver._validate_and_clamp_knobs(
            "custom_fx", {"wet_dry": 150.0}
        )
        assert validated == {"wet_dry": 100.0}
        assert not refused, refused
        assert any("wet_dry" in r for r in clamp_reports), clamp_reports
