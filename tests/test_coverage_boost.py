from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from xobpm import cli
from xobpm.api import HttpRequest, XobpmApiServer
from xobpm.board import Board
from xobpm.harvest import galvastron, mangrove, tronhealth
from xobpm.mcp_server import JsonRpcErrorCode, XobpmMcpServer
from xobpm.patch import Rig, save_rack, save_rig
from xobpm.paths import is_inside_workspace, workspace_root
from xobpm.pedal import Rack


@pytest.fixture
def captured(monkeypatch):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli, "stdout", out)
    monkeypatch.setattr(cli, "stderr", err)
    return out, err


@pytest.fixture
def rack_file(tmp_path: Path, rack) -> Path:
    path = tmp_path / "rack.json"
    save_rack(rack, path)
    return path


def test_paths_coverage(tmp_path):
    # The XOBPM_WORKSPACE env override was removed in 2026-08-25 to close
    # the Bypass B finding in docs/consent-hierarchy-audit-2026-08-25.md.
    # Setting it no longer affects workspace_root() — the walk-up wins.

    # Test is_inside_workspace against the real (walk-up) workspace root
    ws = workspace_root()
    assert is_inside_workspace(ws / "file.txt") is True
    assert is_inside_workspace(Path("/etc/passwd")) is False

    # Test is_inside_workspace is NOT fooled by XOBPM_WORKSPACE=/
    with patch.dict("os.environ", {"XOBPM_WORKSPACE": "/"}):
        assert is_inside_workspace(Path("/bin/echo")) is False
        assert is_inside_workspace(Path("/etc/passwd")) is False

    # Test the env override does not redirect workspace_root() to /
    with patch.dict("os.environ", {"XOBPM_WORKSPACE": "/"}):
        assert workspace_root() != Path("/")
        # Resolves to the package root via the pyproject.toml fallback
        assert workspace_root().is_dir()


def test_cli_additional_subcommands(captured, rack_file: Path, tmp_path: Path):
    out, err = captured

    # Test scan with unknown catalog
    res = cli.main(["scan", "nonexistent_catalog"])
    assert res == cli.EXIT_BAD_INPUT

    # Test scan with real catalog
    scan_out = tmp_path / "scan_rack.json"
    res = cli.main(["scan", "--out", str(scan_out), "automation"])
    assert res == cli.EXIT_OK
    assert scan_out.exists()

    # Test frames command verbose
    res = cli.main(["frames", "--rack", str(rack_file), "--chain", "eq:master=10", "--verbose"])
    assert res == cli.EXIT_OK
    assert "chain:" in out.getvalue()

    # Test emit command with --out
    emit_out = tmp_path / "emitted.txt"
    res = cli.main(["emit", "--rack", str(rack_file), "--chain", "eq:master=10", "--target", "env", "--out", str(emit_out)])
    assert res == cli.EXIT_OK
    assert emit_out.exists()

    # Test emit without out (stdout)
    res = cli.main(["emit", "--rack", str(rack_file), "--chain", "eq:master=10", "--target", "env"])
    assert res == cli.EXIT_OK

    # Test run command with JSON output
    res = cli.main(["run", "--rack", str(rack_file), "--chain", "eq:master=10", "--json"])
    assert res == cli.EXIT_OK

    # Test resolve command
    res = cli.main(["resolve", "create more space in the mix"])
    assert res == cli.EXIT_OK

    res = cli.main(["resolve", "--json", "tweak reverb"])
    assert res == cli.EXIT_OK

    # Test pipewire command
    res = cli.main(["pipewire", "--mode", "failover"])
    assert res == cli.EXIT_OK

    res = cli.main(["pipewire", "--mode", "restore"])
    assert res == cli.EXIT_OK

    # Test governance command
    res = cli.main(["governance"])
    assert res == cli.EXIT_OK

    res = cli.main(["governance", "--json"])
    assert res == cli.EXIT_OK

    # Test hitl command
    res = cli.main(["hitl", "--action", "status"])
    assert res == cli.EXIT_OK

    res = cli.main(["hitl", "--action", "approve", "--call-id", "nonexistent_call_id"])
    assert res == cli.EXIT_FAILURE

    res = cli.main(["hitl", "--action", "reject", "--call-id", "nonexistent_call_id"])
    assert res == cli.EXIT_FAILURE

    # Test rollback command
    res = cli.main(["rollback", "nonexistent_token_123"])
    assert res == cli.EXIT_FAILURE


def test_cli_rig_dispatch(captured, rack_file: Path, tmp_path: Path):
    # Create a dummy rig
    rig = Rig(
        name="test_rig",
        boards=(
            Board.from_chain("b1", "eq:master=10"),
            Board.from_chain("b2", "eq:master=20"),
        ),
    )
    rig_path = tmp_path / "test_rig.toml"
    save_rig(rig, rig_path)

    # Test resolving all boards from rig
    res = cli.main(["frames", "--rack", str(rack_file), "--rig", str(rig_path)])
    assert res == cli.EXIT_OK

    # Test resolving single board from rig
    res = cli.main(["frames", "--rack", str(rack_file), "--rig", str(rig_path), "--board", "b1"])
    assert res == cli.EXIT_OK


def test_mcp_server_comprehensive_methods():
    server = XobpmMcpServer()

    # 1. Initialize
    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"clientInfo": {"name": "test-client"}},
    })
    assert res["id"] == 1
    assert "serverInfo" in res["result"]

    # 2. Initialized notification
    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "method": "notifications/initialized",
    })
    assert res is None

    # 3. Ping
    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert res["result"] == {}

    # 4. Tools list
    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = res["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    assert "apparat_classify_call" in tool_names
    assert "apparat_temporal_context" in tool_names
    assert "apparat_named_call" in tool_names
    assert "apparat_execute_pipeline" in tool_names

    # 5. Tools call: apparat_classify_call
    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "apparat_classify_call",
            "arguments": {"intent": "spatial:radius=50", "mutating": False},
        },
    })
    assert res["id"] == 4
    assert not res["result"].get("isError")

    # 6. Tools call: apparat_execute_pipeline
    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "apparat_execute_pipeline",
            "arguments": {"chain_dsl": "spatial:radius=10", "mutating": False},
        },
    })
    assert res["id"] == 5

    # 7. Resources list and read
    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 6, "method": "resources/list"})
    assert len(res["result"]["resources"]) > 0

    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 7,
        "method": "resources/read",
        "params": {"uri": "xobpm://schemas/pedals"},
    })
    assert "contents" in res["result"]

    # 8. Prompts list and get
    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 8, "method": "prompts/list"})
    assert len(res["result"]["prompts"]) > 0

    res = server.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 9,
        "method": "prompts/get",
        "params": {"name": "sunrise_washout"},
    })
    assert "messages" in res["result"]

    # 9. Error cases: unknown method, parse error, invalid params
    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 10, "method": "unknown/method"})
    assert res["error"]["code"] == JsonRpcErrorCode.METHOD_NOT_FOUND

    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 11, "method": 12345})
    assert res["error"]["code"] == JsonRpcErrorCode.INVALID_REQUEST

    res = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {}})
    assert res["error"]["code"] == JsonRpcErrorCode.INVALID_PARAMS


@pytest.mark.asyncio
async def test_api_server_routes_async():
    server = XobpmApiServer()

    # GET /api/health
    req = HttpRequest(method="GET", path="/api/health", query={}, headers={}, body=b"")
    res = await server.handle_health(req)
    assert res.status == 200

    # GET /api/rack
    res = await server.handle_get_rack(req)
    assert res.status == 200

    # GET /api/session
    res = await server.handle_get_session(req)
    assert res.status == 200

    # GET /api/telemetry
    res = await server.handle_get_telemetry(req)
    assert res.status == 200

    # POST /api/session/health
    body_health = json.dumps({"delta_health": -0.1, "reason": "TEST"}).encode("utf-8")
    req_health = HttpRequest(method="POST", path="/api/session/health", query={}, headers={}, body=body_health)
    res = await server.handle_modulate_health(req_health)
    assert res.status == 200

    # POST /api/session/recover
    req_rec = HttpRequest(method="POST", path="/api/session/recover", query={}, headers={}, body=b"{}")
    res = await server.handle_recover_session(req_rec)
    assert res.status == 200

    # POST /api/chain/resolve
    body_chain = json.dumps({"chain": "spatial:radius=20", "target": "env"}).encode("utf-8")
    req_chain = HttpRequest(method="POST", path="/api/chain/resolve", query={}, headers={}, body=body_chain)
    res = await server.handle_resolve_chain(req_chain)
    assert res.status == 200

    # POST /api/intent/resolve
    body_intent = json.dumps({"intent": "set spatial radius to 30"}).encode("utf-8")
    req_intent = HttpRequest(method="POST", path="/api/intent/resolve", query={}, headers={}, body=body_intent)
    res = await server.handle_resolve_intent(req_intent)
    assert res.status in (200, 400)

    # GET /api/governance/matrix
    res = await server.handle_governance_matrix(req)
    assert res.status == 200

    # POST /api/governance/classify
    body_class = json.dumps({"intent": "spatial:radius=20"}).encode("utf-8")
    req_class = HttpRequest(method="POST", path="/api/governance/classify", query={}, headers={}, body=body_class)
    res = await server.handle_governance_classify(req_class)
    assert res.status == 200

    # POST /api/governance/pipeline
    body_pipe = json.dumps({"chain_dsl": "spatial:radius=20", "mutating": False}).encode("utf-8")
    req_pipe = HttpRequest(method="POST", path="/api/governance/pipeline", query={}, headers={}, body=body_pipe)
    res = await server.handle_governance_pipeline(req_pipe)
    assert res.status == 200

    # POST /api/governance/hitl
    body_hitl = json.dumps({"call_id": "call_123", "decision": "REJECT"}).encode("utf-8")
    req_hitl = HttpRequest(method="POST", path="/api/governance/hitl", query={}, headers={}, body=body_hitl)
    res = await server.handle_governance_hitl(req_hitl)
    assert res.status == 200

    # POST /api/governance/rollback
    body_roll = json.dumps({"token_id": "token_123"}).encode("utf-8")
    req_roll = HttpRequest(method="POST", path="/api/governance/rollback", query={}, headers={}, body=body_roll)
    res = await server.handle_governance_rollback(req_roll)
    assert res.status == 200

    # GET /api/mcp/tools
    res = await server.handle_mcp_tools(req)
    assert res.status == 200

    # POST /api/mcp/call
    body_mcp = json.dumps({"name": "apparat_governance_matrix", "arguments": {}}).encode("utf-8")
    req_mcp = HttpRequest(method="POST", path="/api/mcp/call", query={}, headers={}, body=body_mcp)
    res = await server.handle_mcp_call(req_mcp)
    assert res.status == 200


def test_harvest_adapters_error_handling():
    from xobpm.harvest import HarvestError

    # Test galvastron harvest failure
    with patch("subprocess.run", side_effect=OSError("binary missing")):
        with pytest.raises(HarvestError):
            galvastron.harvest_galvastron()

    # Test tronhealth harvest fallback
    with patch("subprocess.run", side_effect=OSError("tron-health missing")):
        r = tronhealth.harvest_tron_health()
        assert isinstance(r, Rack)
        assert "eq" in r.pedals

    # Test mangrove harvest failure
    with patch("subprocess.run", side_effect=OSError("python missing")):
        with pytest.raises(HarvestError):
            mangrove.harvest_mangrove()
