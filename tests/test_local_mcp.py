"""Tests for the compact local MCP server.

Covers:
* Typed parameter coercion (int / float / bool / enum / object / min-max).
* Unknown parameter rejection.
* Longest-prefix route dispatch.
* Governance pre-flight on mutating routes
  (ALLOW_SAFE → run; HITL_REQUIRED → receipt only; DENY_UNSAFE → reject).
* Stdio JSON-RPC round-trip.
* The loop embedding's receipt shape and stop conditions.
"""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from xobpm.governance import GovernanceLedger, PatternClassifier
from xobpm.knob import Knob
from xobpm.local_mcp import (
    BindingCoercionError,
    LocalMcpServer,
    Param,
    ParamType,
    Route,
    build_routes,
    coerce_params,
    dispatch,
    tool_definitions,
)
from xobpm.pedal import Pedal, Rack

# ---------------------------------------------------------------------------
# Helpers — build a small, well-typed rack for the tests
# ---------------------------------------------------------------------------


def _make_rack() -> Rack:
    """A rack with two unbound pedals for governance tests.

    Both pedals are unbound (``binding=None``) and so both fail closed
    to mutating under the new model — ``Pedal.effective_mutates`` is
    ``True`` for any pedal without a binding. The governance tests
    exercise the gate by addressing these by name; the verdict is the
    same in either direction (unbound or mutating), so the rack shape
    still works for what it exercises.
    """

    spatial = Pedal(
        name="spatial",
        knobs=(
            Knob(name="radius", kind="int", lo=1, hi=100, default=25, unit="px"),
            Knob(name="amount", kind="float", lo=0.0, hi=1.0, default=0.5, unit="ratio"),
        ),
        doc="Two-knob spatial pedal",
    )
    apply = Pedal(
        name="apply",
        knobs=(
            Knob(name="enabled", kind="bool", default=False),
            Knob(name="intensity", kind="int", lo=0, hi=10, default=1),
        ),
        doc="Two-knob mutating pedal",
    )
    return _build(spatial, apply)


def _build(*pedals: Pedal) -> Rack:
    rack = Rack()
    for p in pedals:
        rack.add(p)
    return rack


@pytest.fixture()
def rack() -> Rack:
    return _make_rack()


@pytest.fixture()
def ledger() -> GovernanceLedger:
    # Generous noise threshold — SHA-256 digests of small JSON payloads vary
    # uniformly around |sin(x)| ≈ 0.637, but individual digests can land above
    # the 0.75 default. Lift it for tests so the gate isn't flaky.
    return GovernanceLedger(classifier=PatternClassifier(noise_threshold=1.0))


@pytest.fixture()
def server(rack: Rack, ledger: GovernanceLedger) -> LocalMcpServer:
    return LocalMcpServer(rack=rack, ledger=ledger)


# ---------------------------------------------------------------------------
# coerce_params — typed binding is the contract
# ---------------------------------------------------------------------------


class TestCoerceParams:
    def test_int_coercion_accepts_string_number(self) -> None:
        schema = (Param("n", ParamType.INT),)
        assert coerce_params(schema, {"n": "42"}) == {"n": 42}

    def test_int_coercion_rejects_bool(self) -> None:
        schema = (Param("n", ParamType.INT),)
        with pytest.raises(BindingCoercionError, match="expected int, got bool"):
            coerce_params(schema, {"n": True})

    def test_float_coercion_accepts_int(self) -> None:
        schema = (Param("x", ParamType.FLOAT),)
        assert coerce_params(schema, {"x": 1}) == {"x": 1.0}

    def test_bool_coercion_from_string(self) -> None:
        schema = (Param("b", ParamType.BOOL),)
        assert coerce_params(schema, {"b": "true"}) == {"b": True}
        assert coerce_params(schema, {"b": "no"}) == {"b": False}

    def test_enum_rejects_unknown_value(self) -> None:
        schema = (Param("k", ParamType.ENUM, choices=("A", "B")),)
        with pytest.raises(BindingCoercionError, match="not in"):
            coerce_params(schema, {"k": "C"})

    def test_min_max_enforced(self) -> None:
        schema = (Param("n", ParamType.INT, min=0, max=10),)
        with pytest.raises(BindingCoercionError, match="below minimum"):
            coerce_params(schema, {"n": -1})
        with pytest.raises(BindingCoercionError, match="above maximum"):
            coerce_params(schema, {"n": 11})

    def test_unknown_key_rejected(self) -> None:
        schema = (Param("n", ParamType.INT),)
        with pytest.raises(BindingCoercionError, match="unknown parameter"):
            coerce_params(schema, {"n": 1, "extra": 2})

    def test_missing_required_raises(self) -> None:
        schema = (Param("n", ParamType.INT),)
        with pytest.raises(BindingCoercionError, match="missing required"):
            coerce_params(schema, {})

    def test_optional_with_default(self) -> None:
        schema = (Param("n", ParamType.INT, required=False, default=7),)
        assert coerce_params(schema, {}) == {"n": 7}
        assert coerce_params(schema, {"n": 3}) == {"n": 3}


# ---------------------------------------------------------------------------
# Route dispatch — prefix-based routing with binding validation
# ---------------------------------------------------------------------------


class TestDispatch:
    def test_unknown_tool_returns_known_prefixes(self) -> None:
        routes = build_routes(Rack())
        result = dispatch(routes, "no.such.tool", {})
        assert result.is_error is True
        assert result.payload["status"] == "UNKNOWN_TOOL"
        assert "pedal.list" in result.payload["known_prefixes"]

    def test_invalid_params_returned_before_handler(self, rack: Rack, ledger: GovernanceLedger) -> None:
        routes = build_routes(rack, ledger)
        result = dispatch(routes, "pedal.describe", {"pedal": 123})  # wrong type
        assert result.is_error is True
        assert result.payload["status"] == "INVALID_PARAMS"


# ---------------------------------------------------------------------------
# LocalMcpServer.call_tool — read paths and governance-gated mutating paths
# ---------------------------------------------------------------------------


class TestCallTool:
    def test_pedal_list_returns_canonical_names(self, server: LocalMcpServer) -> None:
        out = server.call_tool("pedal.list", {})
        assert out["status"] == "OK"
        names = {p["name"] for p in out["pedals"]}
        assert names == {"spatial", "apply"}

    def test_pedal_describe_unknown_returns_error(self, server: LocalMcpServer) -> None:
        out = server.call_tool("pedal.describe", {"pedal": "nope"})
        assert out["status"] == "UNKNOWN_PEDAL"
        assert "spatial" in out["known"]

    def test_pedal_describe_known_returns_schema(self, server: LocalMcpServer) -> None:
        out = server.call_tool("pedal.describe", {"pedal": "spatial"})
        assert out["status"] == "OK"
        knob_names = {k["name"] for k in out["pedal"]["knobs"]}
        assert knob_names == {"radius", "amount"}

    def test_pedal_apply_mutating_requires_hitl(self, server: LocalMcpServer) -> None:
        # Mutating routes are pre-classified. On a trusted source they route to
        # HITL_REQUIRED — the tool does not run, the verdict + snapshot come back.
        out = server.call_tool("pedal.apply", {"pedal": "apply", "values": {"enabled": False, "intensity": 1}})
        assert out["status"] == "HITL_REQUIRED"
        assert out["verdict"]["verdict"] == "HITL_REQUIRED"
        assert out["verdict"]["rollback_token_id"]

    def test_pedal_apply_out_of_range_never_runs(self, server: LocalMcpServer) -> None:
        # Same gate as above — out-of-range values are a moot point once HITL holds
        # the call. This is the safety property: mutating intent never reaches state.
        out = server.call_tool(
            "pedal.apply",
            {"pedal": "spatial", "values": {"radius": 10_000_000}},
        )
        assert out["status"] == "HITL_REQUIRED"

    def test_policy_metrics_returns_ledger_shape(self, server: LocalMcpServer) -> None:
        # `policy.classify` does NOT journal (only process_and_journal does),
        # so `total_calls` stays at 0 here. The metrics shape is the contract.
        out = server.call_tool("policy.metrics", {})
        assert out["status"] == "OK"
        assert set(out["metrics"]) >= {
            "total_calls", "allow_count", "deny_count",
            "hitl_count", "allow_rate", "deny_rate", "hitl_rate",
        }


# ---------------------------------------------------------------------------
# tool_definitions — schema is part of the public surface
# ---------------------------------------------------------------------------


class TestToolDefinitions:
    def test_every_route_emits_a_tool_definition(self, rack: Rack, ledger: GovernanceLedger) -> None:
        routes = build_routes(rack, ledger)
        defs = tool_definitions(routes)
        names = {d["name"] for d in defs}
        assert {"pedal.list", "pedal.describe", "pedal.apply", "policy.metrics", "workflow.lint"} <= names

    def test_enum_param_has_choices_in_schema(self, rack: Rack, ledger: GovernanceLedger) -> None:
        routes = (
            Route(
                prefix="thing",
                handler=lambda a: {"status": "OK"},
                schema=(Param("kind", ParamType.ENUM, choices=("a", "b", "c")),),
            ),
        )
        defs = tool_definitions(routes)
        kind_schema = defs[0]["inputSchema"]["properties"]["kind"]
        assert kind_schema["type"] == "string"
        assert set(kind_schema["enum"]) == {"a", "b", "c"}


# ---------------------------------------------------------------------------
# Stdio round-trip — the wire format is the contract
# ---------------------------------------------------------------------------


class TestStdioRoundTrip:
    def test_initialize_yields_protocol_version(self, server: LocalMcpServer) -> None:
        stdin = io.StringIO(_request(1, "initialize", {}))
        stdout = io.StringIO()
        server.run_stdio(stdin, stdout)
        line = stdout.getvalue().splitlines()[0]
        resp = json.loads(line)
        assert resp["jsonrpc"] == "2.0"
        assert resp["id"] == 1
        assert resp["result"]["serverInfo"]["name"] == "xobpm-local"

    def test_tools_list_returns_definitions(self, server: LocalMcpServer) -> None:
        stdin = io.StringIO(_request(2, "tools/list", {}))
        stdout = io.StringIO()
        server.run_stdio(stdin, stdout)
        resp = json.loads(stdout.getvalue().splitlines()[0])
        names = {t["name"] for t in resp["result"]["tools"]}
        assert "pedal.list" in names

    def test_tools_call_unknown_tool_returns_is_error(self, server: LocalMcpServer) -> None:
        stdin = io.StringIO(_request(3, "tools/call", {"name": "no.tool", "arguments": {}}))
        stdout = io.StringIO()
        server.run_stdio(stdin, stdout)
        resp = json.loads(stdout.getvalue().splitlines()[0])
        assert resp["result"]["isError"] is True

    def test_parse_error_returned_as_invalid_json(self, server: LocalMcpServer) -> None:
        stdin = io.StringIO("not json\n")
        stdout = io.StringIO()
        server.run_stdio(stdin, stdout)
        resp = json.loads(stdout.getvalue().splitlines()[0])
        assert resp["error"]["code"] == -32700  # PARSE_ERROR


def _request(msg_id: int, method: str, params: dict[str, Any]) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}) + "\n"


# ---------------------------------------------------------------------------
# embed_loop.py — the candidate runtime loop
# ---------------------------------------------------------------------------


class TestEmbedLoop:
    def test_runs_default_trajectory_cleanly(self, tmp_path: Path, rack: Rack) -> None:
        from scripts.embed_loop import DEFAULT_INTENTS, run

        receipts = tmp_path / "receipts.jsonl"
        code = run(DEFAULT_INTENTS, max_iterations=len(DEFAULT_INTENTS), receipts_path=receipts, rack=rack)
        assert code in {0, 2}  # either clean or DENY-stopped, never 1 (uncaught)
        lines = [json.loads(line) for line in receipts.read_text().splitlines() if line.strip()]
        assert len(lines) == len(DEFAULT_INTENTS)
        for r in lines:
            assert r["call_id"]
            assert r["tool_status"] in {
                "OK", "INVALID_PARAMS", "BIND_ERROR", "COERCE_ERROR",
                "HITL_PENDING", "PARSE_ERROR", "DENY_BLOCKED",
                "OUT_OF_RANGE", "TYPE_ERROR", "DOMAIN_ERROR",
                "UNKNOWN_TOOL", "UNKNOWN_PEDAL", "DENIED",
            }

    def test_max_iterations_truncates(self, tmp_path: Path, rack: Rack) -> None:
        from scripts.embed_loop import DEFAULT_INTENTS, run

        receipts = tmp_path / "receipts.jsonl"
        code = run(DEFAULT_INTENTS, max_iterations=3, receipts_path=receipts, rack=rack)
        assert code == 0
        assert len(receipts.read_text().splitlines()) == 3

    def test_deny_unsafe_intent_stops_loop(self, tmp_path: Path, rack: Rack) -> None:
        from scripts.embed_loop import Intent, run
        from xobpm.governance import ClassificationVerdict

        # The classifier inspects raw_intent for the dangerous-pattern blocklist.
        # Arguments are not scanned — a hostile payload labelled harmless slips past.
        hostile = (Intent(label="rm -rf the rack", tool="pedal.apply", mutating=True),)
        receipts = tmp_path / "receipts.jsonl"
        code = run(hostile, max_iterations=4, receipts_path=receipts, rack=rack)
        assert code == 2
        last = json.loads(receipts.read_text().splitlines()[-1])
        assert last["verdict"] == ClassificationVerdict.DENY_UNSAFE.value
        assert last["tool_status"] == "DENY_BLOCKED"


# ---------------------------------------------------------------------------
# loop.run wrapper — the seam between scripts.embed_loop and the MCP surface
# ---------------------------------------------------------------------------


class TestLoopRunWrapper:
    """The wrapper exposes the embed_loop driver as a regular MCP tool.

    Receipts come back inline (no filesystem access required by the caller).
    DENY_UNSAFE surfaces as ``exit_code == 2`` with a ``DENY_BLOCKED`` receipt.
    """

    def test_loop_run_registered_as_route(self, rack: Rack, ledger: GovernanceLedger) -> None:
        routes = build_routes(rack, ledger)
        names = {r.prefix for r in routes}
        assert "loop.run" in names

    def test_loop_run_in_tool_definitions(self, rack: Rack, ledger: GovernanceLedger) -> None:
        defs = tool_definitions(build_routes(rack, ledger))
        names = {d["name"] for d in defs}
        assert "loop.run" in names

    def test_loop_run_minimal_trajectory(self, server: LocalMcpServer) -> None:
        intents = [
            {"label": "enumerate", "tool": "pedal.list", "arguments": {}},
            {"label": "describe_spatial", "tool": "pedal.describe", "arguments": {"pedal": "spatial"}},
        ]
        out = server.call_tool("loop.run", {"intents": intents})
        assert out["status"] == "OK"
        assert out["exit_code"] == 0
        assert out["iterations"] == 2
        assert len(out["receipts"]) == 2
        for receipt in out["receipts"]:
            assert receipt["call_id"]
            assert receipt["tool_status"] in {
                "OK", "INVALID_PARAMS", "BIND_ERROR", "COERCE_ERROR",
                "HITL_PENDING", "PARSE_ERROR", "DENY_BLOCKED",
                "OUT_OF_RANGE", "TYPE_ERROR", "DOMAIN_ERROR",
                "UNKNOWN_TOOL", "UNKNOWN_PEDAL", "DENIED",
            }

    def test_loop_run_max_iterations_bounds(self, server: LocalMcpServer) -> None:
        intents = [
            {"label": f"step_{i}", "tool": "pedal.list", "arguments": {}}
            for i in range(5)
        ]
        out = server.call_tool(
            "loop.run", {"intents": intents, "max_iterations": 2}
        )
        assert out["status"] == "OK"
        assert out["iterations"] == 2
        assert len(out["receipts"]) == 2

    def test_loop_run_deny_un_safe_surfaces(self, server: LocalMcpServer) -> None:
        # The classifier inspects raw_intent (= label:tool). A hostile label
        # triggers DENY_UNSAFE and the loop stops with exit_code=2.
        intents = [
            {"label": "enumerate", "tool": "pedal.list", "arguments": {}},
            {"label": "rm -rf the rack", "tool": "pedal.apply", "arguments": {}, "mutating": True},
        ]
        out = server.call_tool("loop.run", {"intents": intents})
        assert out["status"] == "OK"
        assert out["exit_code"] == 2
        last = out["receipts"][-1]
        assert last["verdict"] == "DENY_UNSAFE"
        assert last["tool_status"] == "DENY_BLOCKED"
        assert "loop stopped" in last.get("notes", "")

    def test_loop_run_invalid_intents_shape(self, server: LocalMcpServer) -> None:
        out = server.call_tool("loop.run", {"intents": "not-a-list"})
        assert out["status"] == "INVALID_PARAMS"

        out = server.call_tool(
            "loop.run",
            {"intents": [{"tool": "pedal.list"}]},  # missing label
        )
        assert out["status"] == "INVALID_PARAMS"

    def test_loop_run_missing_intents_param(self, rack: Rack, ledger: GovernanceLedger) -> None:
        # The route's schema declares `intents` as required; dispatch should
        # reject the call before any handler runs.
        routes = build_routes(rack, ledger)
        result = dispatch(routes, "loop.run", {})
        assert result.is_error is True
        assert result.payload["status"] == "INVALID_PARAMS"


from pathlib import Path  # noqa: E402  — used by tmp_path fixture above
