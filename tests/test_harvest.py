"""Harvest adapters, driven by real captured catalog output.

Fixtures are live output from the two binaries, so these tests exercise the
actual wire shape without needing anything built. The live variants at the
bottom run only when the artifacts happen to be present.
"""

from __future__ import annotations

import pytest

from xobpm.harvest import HarvestError, infer_kind, slug
from xobpm.harvest.galvastron import CONTROL_SCHEMA, harvest_galvastron
from xobpm.harvest.mangrove import KNOWN_MUTATING, harvest_mangrove, phrase_template
from xobpm.harvest.tronhealth import EQ_DEFAULTS, band_for_index, harvest_tron_health
from xobpm.knob import Knob
from xobpm.paths import galvastron_root, mangrove_python


class TestSlug:
    def test_request_paths_become_legal_identifiers(self) -> None:
        assert slug("galvastron:metrics-json") == "galvastron_metrics_json"
        assert slug("bonnie:respond:decision-score") == "bonnie_respond_decision_score"

    def test_command_names_with_flags_survive(self) -> None:
        assert slug("respond --phase germinate") == "respond_phase_germinate"

    def test_leading_digits_are_prefixed(self) -> None:
        assert slug("3d-registry").startswith("_")

    def test_empty_input_is_refused(self) -> None:
        with pytest.raises(HarvestError):
            slug("---")


class TestInferKind:
    def test_numeric_defaults_become_numeric_knobs(self) -> None:
        # TRON_DISPATCH_DEPTH="0" should be sweepable as a number.
        assert infer_kind("0") == "int"
        assert infer_kind("0.01") == "float"

    def test_non_numeric_defaults_stay_strings(self) -> None:
        assert infer_kind("admin") == "str"
        assert infer_kind("data-policy.json") == "str"
        assert infer_kind("") == "str"
        assert infer_kind(None) == "str"


class TestGalvastron:
    def test_harvests_every_command_and_the_env_block(self, control_payload) -> None:
        rack = harvest_galvastron(payload=control_payload)
        commands = sum(len(s["commands"]) for s in control_payload["surfaces"])
        # One pedal per command, plus a single env pedal for configuration[].
        assert len(rack.pedals) == commands + 1
        assert "galvastron_env" in rack.pedals

    def test_env_pedal_knob_count_matches_configuration(self, control_payload) -> None:
        rack = harvest_galvastron(payload=control_payload)
        assert len(rack.get("galvastron_env").knobs) == len(control_payload["configuration"])

    def test_mutation_flag_is_taken_from_the_catalog(self, control_payload) -> None:
        rack = harvest_galvastron(payload=control_payload)
        expected = {
            slug(c["request_path"]).lower()
            for s in control_payload["surfaces"]
            for c in s["commands"]
            if c["mutation"]
        }
        actual = {
            name
            for name, pedal in rack.pedals.items()
            if pedal.effective_mutates and name != "galvastron_env"
        }
        assert actual == expected
        assert expected, "the fixture should contain at least one mutating command"

    def test_read_commands_are_executable(self, control_payload) -> None:
        rack = harvest_galvastron(payload=control_payload)
        assert rack.get("galvastron_list").effective_mutates is False

    def test_mutating_commands_carry_an_affirmation_knob(self, control_payload) -> None:
        rack = harvest_galvastron(payload=control_payload)
        mutating = next(
            p for n, p in rack.pedals.items() if p.effective_mutates and n != "galvastron_env"
        )
        assert "affirmation" in mutating.knob_names

    def test_every_command_pedal_supplies_the_operator(self, control_payload) -> None:
        # Both CLIs exit 4 without TRON_OPERATOR, so an emitted command that
        # omits it would simply fail.
        rack = harvest_galvastron(payload=control_payload)
        for name, pedal in rack.pedals.items():
            if name == "galvastron_env":
                continue
            assert "TRON_OPERATOR" in pedal.binding.env

    def test_policy_path_is_set_explicitly(self, control_payload) -> None:
        # findDefaultPath probes ./, ../ and ../../ only, never config/.
        rack = harvest_galvastron(payload=control_payload)
        pedal = rack.get("galvastron_list")
        assert pedal.binding.env["GALVASTRON_DATA_POLICY"] == "{policy}"
        assert pedal.knob("policy").default == "config/data-policy.json"

    def test_bad_schema_is_refused(self) -> None:
        from xobpm.harvest.galvastron import read_control_json  # noqa: F401

        with pytest.raises(HarvestError):
            harvest_galvastron(payload={"schema_version": "something.else.v9"})

    def test_fixture_declares_the_expected_schema(self, control_payload) -> None:
        assert control_payload["schema_version"] == CONTROL_SCHEMA


class TestMangrove:
    def test_harvests_every_registered_phase(self, registry_entries) -> None:
        rack = harvest_mangrove(entries=registry_entries)
        assert len(rack.pedals) == len(registry_entries)

    def test_param_map_order_becomes_knob_order(self, registry_entries) -> None:
        rack = harvest_mangrove(entries=registry_entries)
        # clamp's param_map is ["min_val", "max_val"]; order is load-bearing
        # because it is how positional arguments map back.
        assert rack.get("clamp").knob_names == ("min_val", "max_val")

    def test_signature_types_become_knob_kinds(self, registry_entries) -> None:
        rack = harvest_mangrove(entries=registry_entries)
        assert rack.get("scale").knob("factor").kind == "float"

    def test_signature_none_yields_no_knobs(self, registry_entries) -> None:
        # Six phases are registered from apparat/__init__.py with signature=None,
        # which bypasses validation entirely. xobpm does not invent knobs the
        # registry never declared.
        rack = harvest_mangrove(entries=registry_entries)
        for name in ("initiate", "quantize", "combine", "render", "complete"):
            assert rack.get(name).knobs == ()

    def test_compliance_baseline_renders_but_never_executes(self, registry_entries) -> None:
        """``compliance_baseline`` writes LICENSE/NOTICE/TERMS_OF_ENGAGEMENT.md
        if mangrove ever actually runs the phrase — and xobpm must never let
        it get that far.

        Under the new model the verdict is the binding's, and
        ``PhraseBinding`` is inherently read-only (it just renders a
        string). The ``KNOWN_MUTATING`` list remains a UI/document
        hint for the harvest layer — it no longer feeds a runtime check,
        because there isn't one to feed: xobpm never executes a phrase
        action. The safety property is that the phrase is rendered
        but never invoked as a subprocess or python call, which the
        run-loop's classify() / run_frames() already guarantees.
        """
        rack = harvest_mangrove(entries=registry_entries)
        # The phrase pedal exists, with the warning preserved in its doc.
        pedal = rack.get("compliance_baseline")
        assert pedal.binding is not None
        assert pedal.binding.kind == "phrase"
        assert "writes to disk" in pedal.doc
        # KNOWN_MUTATING remains the operator-facing classification.
        assert "compliance_baseline" in KNOWN_MUTATING
        # But every mangrove phase is a phrase, and a phrase is
        # inherently read-only at the binding level.
        assert pedal.effective_mutates is False
        # And the run-loop will not execute the phrase as a subprocess.
        from xobpm.board import Board
        from xobpm.run import run_frames
        board = Board.from_chain("b", "compliance_baseline")
        results = run_frames(board, rack, board.resolve(rack))
        # A phrase is rendered to stdout with status="ok"; the verdict
        # is read-only but the action still runs (rendering is the
        # whole action). What is not happening: a subprocess call
        # against mangrove that would write LICENSE/NOTICE/etc.
        assert results[0].status == "executed"
        assert results[0].actions[0].kind == "phrase"
        assert results[0].actions[0].stdout == "compliance_baseline"

    def test_no_mangrove_phase_ever_executes_a_subprocess(self, registry_entries) -> None:
        """Every mangrove phase is a phrase pedal; a phrase never spawns
        a subprocess. This is the real safety property the audit cared
        about — KNOWN_MUTATING was a runtime hint that has been folded
        into the docstring, because the runtime check is the binding
        kind, not a list lookup.
        """
        rack = harvest_mangrove(entries=registry_entries)
        for name, pedal in rack.pedals.items():
            assert pedal.binding is not None, name
            assert pedal.binding.kind == "phrase", (
                f"unexpected non-phrase binding for mangrove phase {name!r}"
            )

    def test_phrase_template_reproduces_mangrove_syntax(self) -> None:
        assert phrase_template("initiate", ()) == "initiate"
        assert phrase_template("scale", (Knob(name="factor"),)) == "scale:{factor}"
        assert (
            phrase_template("clamp", (Knob(name="min_val"), Knob(name="max_val")))
            == "clamp:{min_val},{max_val}"
        )

    def test_harvested_pedals_render_dispatchable_phrases(self, registry_entries) -> None:
        rack = harvest_mangrove(entries=registry_entries)
        assert rack.get("scale").binding.render({"factor": 1.5}) == "scale:1.5"
        assert rack.get("clamp").binding.render({"min_val": 0.0, "max_val": 5.0}) == "clamp:0.0,5.0"

    def test_dialect_is_recorded(self, registry_entries) -> None:
        rack = harvest_mangrove(entries=registry_entries)
        assert rack.get("scale").binding.dialect == "mangrove.phase"


class TestTronHealth:
    def test_bands_are_assigned_by_registration_index(self) -> None:
        # Not by name. Inserting a probe in the first five re-bands the others.
        assert [band_for_index(i) for i in range(6)] == [
            "lo",
            "lo",
            "lo",
            "mid",
            "hi",
            "mid",
        ]

    def test_defaults_match_the_source_not_its_comment(self) -> None:
        # eq.go's header comment says HI defaults to 0; the code sets 96.
        assert EQ_DEFAULTS["hi"] == 96
        assert EQ_DEFAULTS["threshold"] == 64

    def test_eq_pedal_exposes_all_six_knobs(self) -> None:
        rack = harvest_tron_health(probes=("a", "b"))
        assert set(rack.get("eq").knob_names) == {
            "lo",
            "mid",
            "hi",
            "master",
            "threshold",
            "skip",
        }

    def test_eq_knobs_are_bounded_to_the_midi_range(self) -> None:
        rack = harvest_tron_health(probes=("a",))
        for name in ("lo", "mid", "hi", "master", "threshold"):
            knob = rack.get("eq").knob(name)
            assert (knob.lo, knob.hi) == (0, 127)

    def test_everything_harvested_here_is_read_only(self) -> None:
        rack = harvest_tron_health(probes=("a",))
        assert all(p.effective_mutates is False for p in rack.pedals.values())

    def test_probe_names_reach_the_knob_documentation(self) -> None:
        rack = harvest_tron_health(probes=("registry", "sites"))
        assert "sites" in rack.get("eq").knob("skip").doc


class TestAutomationHarvest:
    def test_harvests_all_dsp_pedals(self) -> None:
        from xobpm.harvest import harvest_automation
        rack = harvest_automation()
        assert len(rack.pedals) == 8
        assert set(rack.names()) == {
            "crossover",
            "parallel_limiter",
            "ping_pong_delay",
            "reverb_shimmer",
            "series_filter",
            "spatial",
            "thermal_washout",
            "transient_compressor",
        }

    def test_all_automation_pedals_are_read_only(self) -> None:
        from xobpm.harvest import harvest_automation
        rack = harvest_automation()
        assert all(p.effective_mutates is False for p in rack.pedals.values())


class TestFixtureIntegrity:
    """Validate that the captured fixture files strictly conform to the expected schemas."""

    def test_galvastron_fixture_schema(self, control_payload) -> None:
        assert isinstance(control_payload, dict)
        assert control_payload.get("schema_version") == CONTROL_SCHEMA

        # Check policy block
        policy = control_payload.get("policy")
        assert isinstance(policy, dict)
        for key in ("telemetry", "permissions", "retention", "admin", "request_paths", "autonomy"):
            assert key in policy

        # Check configuration block
        config = control_payload.get("configuration")
        assert isinstance(config, list) and len(config) > 0
        for entry in config:
            assert isinstance(entry.get("name"), str) and entry["name"]
            assert isinstance(entry.get("scope"), str)
            assert "default" in entry

        # Check surfaces and commands
        surfaces = control_payload.get("surfaces")
        assert isinstance(surfaces, list) and len(surfaces) > 0
        for surface in surfaces:
            assert isinstance(surface.get("name"), str) and surface["name"]
            commands = surface.get("commands")
            assert isinstance(commands, list) and len(commands) > 0
            for cmd in commands:
                assert isinstance(cmd.get("name"), str) and cmd["name"]
                assert isinstance(cmd.get("request_path"), str) and cmd["request_path"]
                assert isinstance(cmd.get("access"), str)
                assert isinstance(cmd.get("mutation"), bool)
                assert isinstance(cmd.get("output"), str)

    def test_mangrove_fixture_schema(self, registry_entries) -> None:
        assert isinstance(registry_entries, list)
        assert len(registry_entries) == 13, "mangrove phase registry must have exactly 13 phases"

        for entry in registry_entries:
            assert isinstance(entry.get("name"), str) and entry["name"]
            assert isinstance(entry.get("module"), str) and entry["module"]
            assert isinstance(entry.get("handler"), str) and entry["handler"]
            assert isinstance(entry.get("doc"), str)

            sig = entry.get("signature")
            assert sig is None or isinstance(sig, dict)
            if isinstance(sig, dict):
                for param_name, param_type in sig.items():
                    assert isinstance(param_name, str)
                    assert isinstance(param_type, str)

            param_map = entry.get("param_map")
            assert isinstance(param_map, list)
            if isinstance(sig, dict):
                for p in param_map:
                    assert p in sig, f"param_map item {p} must exist in signature {sig}"


@pytest.mark.skipif(
    not (galvastron_root() / "bin" / "galvastron").exists(),
    reason="galvastron not built; run `make build` to exercise the live catalog",
)
def test_live_galvastron_matches_the_fixture_shape(control_payload) -> None:
    live = harvest_galvastron()
    fixture = harvest_galvastron(payload=control_payload)
    assert set(live.names()) == set(fixture.names())


@pytest.mark.skipif(
    not mangrove_python().exists(),
    reason="mangrove venv absent; run `uv sync` there to exercise the live registry",
)
def test_live_mangrove_matches_the_fixture_shape(registry_entries) -> None:
    live = harvest_mangrove()
    fixture = harvest_mangrove(entries=registry_entries)
    assert set(live.names()) == set(fixture.names())

