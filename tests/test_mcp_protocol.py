"""
Test suite for pure stdlib Model Context Protocol (MCP) server & JSON-RPC 2.0
=============================================================================
"""

import io
import json

import pytest

from xobpm import XobpmMcpServer


class TestMcpJsonRpcProtocol:
    """Validates JSON-RPC 2.0 lifecycle, tool executions, resources, prompts, and stdio transport."""

    def test_initialize_handshake_and_ping(self) -> None:
        server = XobpmMcpServer()

        # 1. Initialize
        req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        }
        res = server.handle_jsonrpc_message(req)
        assert res is not None
        assert res["id"] == 1
        assert "result" in res
        result = res["result"]
        assert result["protocolVersion"] == "2024-11-05"
        assert "tools" in result["capabilities"]
        assert "resources" in result["capabilities"]
        assert "prompts" in result["capabilities"]
        assert result["serverInfo"]["name"] == "xobpm"

        # 2. Initialized Notification (should return None)
        notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        assert server.handle_jsonrpc_message(notif) is None

        # 3. Ping
        ping_req = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        ping_res = server.handle_jsonrpc_message(ping_req)
        assert ping_res == {"jsonrpc": "2.0", "id": 2, "result": {}}

    def test_tools_list_and_call_standard_envelope(self) -> None:
        server = XobpmMcpServer()

        # 1. tools/list
        list_req = {"jsonrpc": "2.0", "id": 10, "method": "tools/list"}
        list_res = server.handle_jsonrpc_message(list_req)
        assert list_res is not None
        tools = list_res["result"]["tools"]
        assert len(tools) == 12
        for t in tools:
            assert "inputSchema" in t
            assert "name" in t
            assert "description" in t

        # 2. tools/call -> apparat_classify_call
        call_req = {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "apparat_classify_call",
                "arguments": {"intent": "inspect_parameters", "source_id": "operator://console"},
            },
        }
        call_res = server.handle_jsonrpc_message(call_req)
        assert call_res is not None
        assert "result" in call_res
        content = call_res["result"]["content"]
        assert isinstance(content, list)
        assert content[0]["type"] == "text"
        assert "ALLOW_SAFE" in content[0]["text"]
        assert call_res["result"]["isError"] is False

    def test_temporal_context_tool_returns_bounded_evidence(self) -> None:
        server = XobpmMcpServer()
        current = {
            "event_id": "evt-current",
            "timestamp": 3.0,
            "kind": "session_degradation",
            "source": "node://edge",
            "state": {"circuit_state": "HALF_OPEN"},
        }
        history = [
            {
                "event_id": "evt-1",
                "timestamp": 1.0,
                "kind": "session_degradation",
                "source": "node://edge",
                "state": {"circuit_state": "HALF_OPEN"},
                "outcome": "observe",
            },
            {
                "event_id": "evt-2",
                "timestamp": 2.0,
                "kind": "session_degradation",
                "source": "node://edge",
                "state": {"circuit_state": "HALF_OPEN"},
                "outcome": "observe",
            },
        ]
        result = server.handle_tool_call(
            "apparat_temporal_context",
            {"current": current, "history": history, "limit": 2},
        )

        assert [event["event_id"] for event in result["past"]] == ["evt-1", "evt-2"]
        assert result["future_pattern"] == "similar conditions may repeat outcome: observe"
        assert result["confidence"] == 0.6
        assert "prediction is advisory only" in result["decision_basis"]
        assert result["nudge"]["title"] == "The World Retreats"
        # "agreeing" evidence is machine-readable, not inferred from confidence.
        assert result["comparable_count"] == 2
        assert result["basis_kind"] == "agreeing"

    def test_temporal_error_names_the_offending_event(self) -> None:
        """A malformed history entry must say WHICH entry, not just that one is bad."""
        server = XobpmMcpServer()
        good = {"event_id": "evt-0", "kind": "startup", "source": "operator://console"}
        with pytest.raises(ValueError, match=r"history\[1\]"):
            server.handle_tool_call(
                "apparat_temporal_context",
                {"current": good, "history": [good, {"kind": "startup"}]},
            )
        with pytest.raises(ValueError, match=r"current.*missing: source"):
            server.handle_tool_call(
                "apparat_temporal_context",
                {"current": {"event_id": "evt-0", "kind": "startup"}},
            )

    def test_temporal_schema_declares_required_event_fields(self) -> None:
        """Schema and _event must not drift apart."""
        server = XobpmMcpServer()
        tools = {tool["name"]: tool for tool in server.get_tool_definitions()}
        for name, key in (
            ("apparat_temporal_context", "current"),
            ("apparat_infer", "current_event"),
        ):
            schema = tools[name]["inputSchema"]["properties"]
            assert schema[key]["required"] == ["event_id", "kind", "source"]
            assert schema["history"]["items"]["required"] == ["event_id", "kind", "source"]

    def test_temporal_context_does_not_predict_without_history(self) -> None:
        server = XobpmMcpServer()
        result = server.handle_tool_call(
            "apparat_temporal_context",
            {
                "current": {
                    "event_id": "evt-current",
                    "kind": "startup",
                    "source": "operator://console",
                }
            },
        )

        assert result["past"] == []
        assert result["confidence"] == 0.0
        assert result["future_pattern"] == "insufficient comparable history; observe"
        # 0.0 here means NO evidence, not weak evidence. basis_kind is what
        # separates the two; confidence alone cannot.
        assert result["comparable_count"] == 0
        assert result["basis_kind"] == "insufficient"

    def test_named_call_emits_non_executable_gesture_data(self) -> None:
        server = XobpmMcpServer()
        result = server.handle_tool_call(
            "apparat_named_call",
            {
                "name": "CARAXES",
                "input_data": {"mode": "self", "signal": "quiet"},
                "output_data": {"mode": "memory", "signal": "quiet"},
                "current_instance": {"session_id": "test-instance"},
                "threshold_override": 0.8,
                "sustain": 0.6,
            },
        )

        assert result["call"] == "CARAXES"
        assert result["changed_keys"] == ["mode"]
        assert result["executable"] is False
        assert result["mode"] == "read-only interpretation"
        assert result["interpretation"]["threshold"] == {
            "observed": None,
            "proposed": 0.8,
            "applied": False,
        }
        assert result["interpretation"]["sustain"]["requested"] == 0.6
        assert result["interpretation"]["grounding"]["session_id"] == "test-instance"
        assert result["interpretation"]["threshold_lever"] == {
            "joint": "threshold",
            "marking": "CARAXES_BOUNDARY",
            "observed_position": None,
            "proposed_position": 0.8,
            "engaged": True,
            "live_state_changed": False,
        }

    def test_grounded_insight_anchors_current_instance_and_narrows_phases(self) -> None:
        server = XobpmMcpServer()
        result = server.handle_tool_call(
            "apparat_grounded_insight",
            {
                "input_values": [1.0, 1.0, 1.0, 1.0],
                "output_values": [1.0, 1.2, 1.0, 1.0],
                "profile": {"preset": "core"},
                "breakpoints": [0.0, 0.5, 1.0],
            },
        )

        assert result["grounding"]["session_id"] == "apparat-governed-01"
        assert result["grounding"]["instance"]["dsp"]["radius"] == 2500.0
        assert result["signal"]["input_dimensions"] == 4
        assert result["phase_windows"]["pre"][1] == result["phase_windows"]["post"][0]
        assert result["phase_windows"]["pre"][0] < result["phase_windows"]["pre"][1]
        assert result["phase_windows"]["post"][0] < result["phase_windows"]["post"][1]
        assert result["disclosure_band"]["scope"] == "current-instance grounded insight"
        assert result["breakpoints"] == [
            {"phase": 0.0, "input_index": 0},
            {"phase": 0.5, "input_index": 2},
            {"phase": 1.0, "input_index": 3},
        ]
        assert result["executable"] is False

    def test_cruise_tool_returns_inert_modulation_chain(self) -> None:
        server = XobpmMcpServer()
        result = server.handle_tool_call(
            "apparat_cruise",
            {"values": [0.2, 0.4, 0.8], "lane_range": [0.2, 0.8], "speed": 1.5},
        )

        assert result["function"] == "cruise"
        assert result["nudges"] == [
            {"ordinal": 1, "phase": 0.75, "before": "release"},
            {"ordinal": 2, "phase": 0.875, "before": "release"},
        ]
        assert result["binding"]["exec()"] == "-"
        assert result["lane_range"] == [0.2, 0.8]

    def test_env_and_inference_tools_dispatch_as_advisory_calls(self) -> None:
        server = XobpmMcpServer()
        env_result = server.handle_tool_call(
            "xobpm_interpret_env",
            {"name": "XOBPM_MODE", "value": "DEBUG", "purpose": "synthesis"},
        )
        inference = server.handle_tool_call(
            "apparat_infer",
            {
                "current_event": {"event_id": "now", "kind": "probe", "source": "local", "state": {}},
                "input_values": [1.0],
            },
        )

        assert env_result["applied"] is False
        assert env_result["executable"] is False
        assert inference["inference"]["recommendation"] == "observe"
        assert inference["executable"] is False

    def test_resources_list_and_read(self) -> None:
        server = XobpmMcpServer()

        # 1. resources/list
        res_list_req = {"jsonrpc": "2.0", "id": 20, "method": "resources/list"}
        res_list_resp = server.handle_jsonrpc_message(res_list_req)
        assert res_list_resp is not None
        resources = res_list_resp["result"]["resources"]
        assert len(resources) >= 6
        uris = {r["uri"] for r in resources}
        assert "xobpm://schemas/pedals" in uris
        assert "xobpm://live/session" in uris
        assert "xobpm://apparat/phases" in uris
        assert "xobpm://apparat/assets" in uris

        # 2. resources/read -> xobpm://schemas/pedals
        read_req = {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "resources/read",
            "params": {"uri": "xobpm://schemas/pedals"},
        }
        read_res = server.handle_jsonrpc_message(read_req)
        assert read_res is not None
        contents = read_res["result"]["contents"]
        assert contents[0]["uri"] == "xobpm://schemas/pedals"
        assert contents[0]["mimeType"] == "application/json"
        pedals_data = json.loads(contents[0]["text"])
        assert "spatial" in pedals_data
        assert "series_filter" in pedals_data

        asset_res = server.handle_resource_read("xobpm://apparat/assets")
        assets = json.loads(asset_res["contents"][0]["text"])
        assert "apparat_temporal_context" in assets["functions"]
        assert assets["nudge"]["title"] == "The World Retreats"

    def test_prompts_list_and_get(self) -> None:
        server = XobpmMcpServer()

        # 1. prompts/list
        p_list_req = {"jsonrpc": "2.0", "id": 30, "method": "prompts/list"}
        p_list_res = server.handle_jsonrpc_message(p_list_req)
        assert p_list_res is not None
        prompts = p_list_res["result"]["prompts"]
        assert len(prompts) == 3
        names = {p["name"] for p in prompts}
        assert "sunrise_washout" in names
        assert "dynamic_space_creation" in names

        # 2. prompts/get -> sunrise_washout
        get_req = {
            "jsonrpc": "2.0",
            "id": 31,
            "method": "prompts/get",
            "params": {"name": "sunrise_washout", "arguments": {"steps": 32}},
        }
        get_res = server.handle_jsonrpc_message(get_req)
        assert get_res is not None
        messages = get_res["result"]["messages"]
        assert len(messages) == 1
        assert "32" in messages[0]["content"]["text"]

    def test_stdio_server_event_loop(self) -> None:
        server = XobpmMcpServer()
        req_lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "xobpm://apparat/phases"}}),
        ]
        in_stream = io.StringIO("\n".join(req_lines) + "\n")
        out_stream = io.StringIO()

        server.run_stdio_server(input_stream=in_stream, output_stream=out_stream)
        output_lines = out_stream.getvalue().strip().split("\n")
        assert len(output_lines) == 2
        r1 = json.loads(output_lines[0])
        r2 = json.loads(output_lines[1])
        assert r1["id"] == 1
        assert r2["id"] == 2
        assert "Apparat SISA 6-Phase Execution Lifecycle" in r2["result"]["contents"][0]["text"]
