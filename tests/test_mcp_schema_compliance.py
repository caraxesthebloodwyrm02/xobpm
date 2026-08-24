"""MCP JSON-RPC 2.0 schema compliance tests.

Complements test_mcp_protocol.py (lifecycle happy-paths) and
test_coverage_boost.py (broad coverage) with strict schema-level
assertions the user flagged as not yet implemented:

* Every tool's inputSchema is a valid JSON Schema object with correct
  ``type``, ``properties``, and ``required`` fields.
* Every tool is individually callable and returns the MCP content envelope.
* Every resource is individually readable and returns the correct MIME type.
* Every prompt is individually retrievable.
* Missing required arguments surface as INVALID_PARAMS, not crashes.
* Unknown tool / resource / prompt names produce the correct JSON-RPC error.
* The stdio transport handles malformed JSON (parse errors).
* Response envelopes always carry ``jsonrpc: "2.0"`` and matching ``id``.
"""

from __future__ import annotations

import io
import json

import pytest

from xobpm.mcp_server import JsonRpcErrorCode, XobpmMcpServer

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def server() -> XobpmMcpServer:
    return XobpmMcpServer()


def _req(msg_id: int, method: str, params: dict | None = None) -> dict:
    msg: dict = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


# ---------------------------------------------------------------------------
# 1. Input schema structural validation
# ---------------------------------------------------------------------------


class TestToolInputSchemaCompliance:
    """Every tool's inputSchema must be a well-formed JSON Schema object."""

    def test_all_tools_have_valid_input_schema(self, server: XobpmMcpServer) -> None:
        tools = server.get_tool_definitions()
        assert len(tools) == 6, f"Expected 6 tools, got {len(tools)}"

        for tool in tools:
            name = tool["name"]
            schema = tool["inputSchema"]

            # Must be a JSON Schema object
            assert schema.get("type") == "object", (
                f"Tool {name!r}: inputSchema.type must be 'object', got {schema.get('type')!r}"
            )

            # Must have a properties dict (even if empty)
            assert "properties" in schema, (
                f"Tool {name!r}: inputSchema must have 'properties'"
            )
            assert isinstance(schema["properties"], dict), (
                f"Tool {name!r}: inputSchema.properties must be a dict"
            )

            # Every property must have a type
            for prop_name, prop_schema in schema["properties"].items():
                assert "type" in prop_schema, (
                    f"Tool {name!r}, property {prop_name!r}: missing 'type'"
                )

    def test_required_fields_are_declared_properties(self, server: XobpmMcpServer) -> None:
        """If a tool declares 'required', every entry must name an existing property."""
        for tool in server.get_tool_definitions():
            name = tool["name"]
            schema = tool["inputSchema"]
            required = schema.get("required", [])
            props = set(schema.get("properties", {}).keys())
            for field in required:
                assert field in props, (
                    f"Tool {name!r}: required field {field!r} is not in properties"
                )

    EXPECTED_REQUIRED = {
        "apparat_classify_call": {"intent"},
        "apparat_execute_pipeline": {"chain_dsl"},
        "apparat_hitl_decision": {"call_id", "decision"},
        "apparat_rollback": {"token_id"},
        "apparat_governance_matrix": set(),
        "xobpm_resolve_intent": {"prompt"},
    }

    def test_each_tool_declares_correct_required_fields(self, server: XobpmMcpServer) -> None:
        for tool in server.get_tool_definitions():
            name = tool["name"]
            actual = set(tool["inputSchema"].get("required", []))
            expected = self.EXPECTED_REQUIRED.get(name)
            assert expected is not None, f"Unexpected tool {name!r}"
            assert actual == expected, (
                f"Tool {name!r}: required={actual}, expected={expected}"
            )


# ---------------------------------------------------------------------------
# 2. Individual tool call coverage
# ---------------------------------------------------------------------------


class TestEveryToolCallable:
    """Each of the 6 tools must be individually callable via tools/call."""

    def test_apparat_classify_call(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(1, "tools/call", {
            "name": "apparat_classify_call",
            "arguments": {"intent": "spatial:radius=50", "mutating": False},
        }))
        assert res["id"] == 1
        assert "result" in res
        assert res["result"]["content"][0]["type"] == "text"
        payload = json.loads(res["result"]["content"][0]["text"])
        assert "verdict" in payload

    def test_apparat_execute_pipeline(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(2, "tools/call", {
            "name": "apparat_execute_pipeline",
            "arguments": {"chain_dsl": "spatial:radius=25"},
        }))
        assert res["id"] == 2
        assert not res["result"].get("isError")
        payload = json.loads(res["result"]["content"][0]["text"])
        assert "phases_executed" in payload
        assert len(payload["phases_executed"]) == 6

    def test_apparat_hitl_decision_not_found(self, server: XobpmMcpServer) -> None:
        """HITL with a nonexistent call_id returns NOT_FOUND (not a crash)."""
        res = server.handle_jsonrpc_message(_req(3, "tools/call", {
            "name": "apparat_hitl_decision",
            "arguments": {"call_id": "nonexistent_999", "decision": "REJECT"},
        }))
        assert res["id"] == 3
        payload = json.loads(res["result"]["content"][0]["text"])
        assert payload["status"] == "NOT_FOUND"

    def test_apparat_rollback_invalid_token(self, server: XobpmMcpServer) -> None:
        """Rollback with a bogus token returns ERROR, not a crash."""
        res = server.handle_jsonrpc_message(_req(4, "tools/call", {
            "name": "apparat_rollback",
            "arguments": {"token_id": "bogus_token_abc"},
        }))
        assert res["id"] == 4
        payload = json.loads(res["result"]["content"][0]["text"])
        assert payload["status"] == "ERROR"

    def test_apparat_governance_matrix(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(5, "tools/call", {
            "name": "apparat_governance_matrix",
            "arguments": {},
        }))
        assert res["id"] == 5
        assert not res["result"].get("isError")
        payload = json.loads(res["result"]["content"][0]["text"])
        assert "metrics" in payload
        assert "pending_hitl_queue" in payload

    def test_xobpm_resolve_intent(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(6, "tools/call", {
            "name": "xobpm_resolve_intent",
            "arguments": {"prompt": "tweak reverb decay"},
        }))
        assert res["id"] == 6
        assert not res["result"].get("isError")


# ---------------------------------------------------------------------------
# 3. Individual resource read coverage
# ---------------------------------------------------------------------------


class TestEveryResourceReadable:
    """Each of the 6 resources must be individually readable."""

    RESOURCE_URIS = [
        "xobpm://schemas/pedals",
        "xobpm://presets/catalog",
        "xobpm://templates/easyeffects",
        "xobpm://apparat/phases",
        "xobpm://live/session",
        "xobpm://live/governance",
    ]

    @pytest.mark.parametrize("uri", RESOURCE_URIS)
    def test_resource_read(self, server: XobpmMcpServer, uri: str) -> None:
        res = server.handle_jsonrpc_message(_req(100, "resources/read", {"uri": uri}))
        assert res["jsonrpc"] == "2.0"
        assert res["id"] == 100
        assert "result" in res, f"Resource {uri!r} returned error: {res.get('error')}"
        contents = res["result"]["contents"]
        assert len(contents) >= 1
        assert contents[0]["uri"] == uri
        assert "mimeType" in contents[0]
        assert len(contents[0]["text"]) > 0

    def test_unknown_resource_uri_returns_error(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(101, "resources/read", {
            "uri": "xobpm://nonexistent/resource",
        }))
        assert "error" in res
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS


# ---------------------------------------------------------------------------
# 4. Individual prompt coverage
# ---------------------------------------------------------------------------


class TestEveryPromptRetrievable:
    """Each of the 3 prompts must be retrievable with default arguments."""

    PROMPTS = ["sunrise_washout", "dynamic_space_creation", "governed_dsp_mutation"]

    @pytest.mark.parametrize("prompt_name", PROMPTS)
    def test_prompt_get(self, server: XobpmMcpServer, prompt_name: str) -> None:
        args = {}
        if prompt_name == "governed_dsp_mutation":
            args = {"target_pedal": "spatial"}
        res = server.handle_jsonrpc_message(_req(200, "prompts/get", {
            "name": prompt_name, "arguments": args,
        }))
        assert res["jsonrpc"] == "2.0"
        assert res["id"] == 200
        assert "result" in res, f"Prompt {prompt_name!r} returned error: {res.get('error')}"
        assert "messages" in res["result"]
        assert len(res["result"]["messages"]) >= 1

    def test_unknown_prompt_returns_error(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(201, "prompts/get", {
            "name": "nonexistent_prompt", "arguments": {},
        }))
        assert "error" in res
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS


# ---------------------------------------------------------------------------
# 5. JSON-RPC error handling compliance
# ---------------------------------------------------------------------------


class TestJsonRpcErrorCompliance:
    """Strict JSON-RPC 2.0 error handling."""

    def test_unknown_tool_name_is_invalid_params(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(300, "tools/call", {
            "name": "nonexistent_tool", "arguments": {},
        }))
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS

    def test_tools_call_without_name_is_invalid_params(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(301, "tools/call", {}))
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS

    def test_resources_read_without_uri_is_invalid_params(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(302, "resources/read", {}))
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS

    def test_prompts_get_without_name_is_invalid_params(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(303, "prompts/get", {}))
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS

    def test_unknown_method_is_method_not_found(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message(_req(304, "nonexistent/method"))
        assert res["error"]["code"] == JsonRpcErrorCode.METHOD_NOT_FOUND

    def test_non_string_method_is_invalid_request(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 305, "method": 42})
        assert res["error"]["code"] == JsonRpcErrorCode.INVALID_REQUEST

    def test_notification_without_id_returns_none(self, server: XobpmMcpServer) -> None:
        res = server.handle_jsonrpc_message({
            "jsonrpc": "2.0", "method": "notifications/initialized",
        })
        assert res is None


# ---------------------------------------------------------------------------
# 6. Response envelope invariants
# ---------------------------------------------------------------------------


class TestResponseEnvelopeInvariants:
    """Every non-notification response must carry jsonrpc: '2.0' and matching id."""

    METHODS = ["initialize", "ping", "tools/list", "resources/list", "prompts/list"]

    @pytest.mark.parametrize("method", METHODS)
    def test_envelope_structure(self, server: XobpmMcpServer, method: str) -> None:
        params = {}
        if method == "initialize":
            params = {"clientInfo": {"name": "test"}}
        res = server.handle_jsonrpc_message(_req(400, method, params))
        assert res is not None
        assert res["jsonrpc"] == "2.0"
        assert res["id"] == 400
        assert "result" in res or "error" in res


# ---------------------------------------------------------------------------
# 7. Stdio parse error handling
# ---------------------------------------------------------------------------


class TestStdioParseErrors:
    """Malformed JSON on stdio must produce a JSON-RPC parse error, not a crash."""

    def test_malformed_json_returns_parse_error(self, server: XobpmMcpServer) -> None:
        in_stream = io.StringIO("{not valid json}\n")
        out_stream = io.StringIO()
        server.run_stdio_server(input_stream=in_stream, output_stream=out_stream)
        output = out_stream.getvalue().strip()
        assert output, "Expected a parse error response, got nothing"
        resp = json.loads(output)
        assert resp["error"]["code"] == JsonRpcErrorCode.PARSE_ERROR

    def test_empty_lines_are_skipped(self, server: XobpmMcpServer) -> None:
        lines = "\n\n" + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n\n"
        in_stream = io.StringIO(lines)
        out_stream = io.StringIO()
        server.run_stdio_server(input_stream=in_stream, output_stream=out_stream)
        output_lines = [line for line in out_stream.getvalue().strip().split("\n") if line]
        assert len(output_lines) == 1
        resp = json.loads(output_lines[0])
        assert resp["result"] == {}
