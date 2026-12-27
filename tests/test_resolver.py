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

    def test_confidence_explicit_pedal_and_knobs(self) -> None:
        plan = resolve_intent("set @reverb wet_dry=0.60 decay=4.0")
        assert plan.confidence == 1.0

    def test_confidence_single_descriptor(self) -> None:
        plan = resolve_intent("make it warm")
        assert plan.confidence == 0.75

    def test_confidence_multiple_descriptors(self) -> None:
        plan = resolve_intent("bright and tight with space")
        assert plan.confidence == 0.6

    def test_confidence_fallback_default(self) -> None:
        plan = resolve_intent("modify audio")
        assert plan.confidence == 0.4

    def test_reasoning_explicit_pedals(self) -> None:
        plan = resolve_intent("tweak @reverb space")
        assert any("@reverb" in reason for reason in plan.reasons)

    def test_reasoning_semantic_match(self) -> None:
        plan = resolve_intent("make it warm")
        assert any("warm" in reason for reason in plan.reasons)

    def test_confidence_in_dict_serialization(self) -> None:
        plan = resolve_intent("set @reverb wet_dry=0.60")
        data = plan.to_dict()
        assert "confidence" in data
        assert isinstance(data["confidence"], float)
        assert 0.0 <= data["confidence"] <= 1.0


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
