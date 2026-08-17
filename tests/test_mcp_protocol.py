"""
Test suite for pure stdlib Model Context Protocol (MCP) server & JSON-RPC 2.0
=============================================================================
"""

import io
import json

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
        assert len(tools) == 5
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
