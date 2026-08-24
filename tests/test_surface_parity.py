"""Unit tests for xobpm API surface parity, route mirroring, and exception safety."""

from __future__ import annotations

import json

import pytest

from xobpm.api import HttpRequest, XobpmApiServer
from xobpm.cli import ServeArgs, main
from xobpm.fastapi_app import (
    ChainEmitRequest,
    ChainResolveRequest,
    ChainRunRequest,
    GovernanceCheckRequest,
    MetricSynthesizeRequest,
    VisualDatagraphRequest,
    WorkflowRunRequest,
    check_governance,
    context_visualizer,
    emit_chain,
    get_rack,
    get_session_state,
    health_check,
    inspect_workflow,
    resolve_chain,
    run_chain,
    run_workflow,
    synthesize_data_metrics,
    visualize_datagraph,
)


class TestFastApiSurfaceParity:
    """Verifies that FastAPI surface handles all mirrored endpoints and domain exceptions cleanly."""

    def test_health_endpoints(self) -> None:
        res = health_check()
        assert res["status"] == "healthy"

    def test_rack_endpoint(self) -> None:
        res = get_rack()
        assert res["total"] >= 6

    def test_session_endpoint(self) -> None:
        res = get_session_state()
        assert "session_id" in res
        assert "gauges" in res
        assert "health" in res["gauges"]

    def test_chain_resolve(self) -> None:
        req = ChainResolveRequest(chain_dsl="spatial:radius=25")
        res = resolve_chain(req)
        assert res["total_frames"] >= 1

    def test_chain_emit(self) -> None:
        req = ChainEmitRequest(chain_dsl="spatial:radius=25", format="phrase")
        res = emit_chain(req)
        assert res["format"] == "phrase"
        assert "rendered" in res

    def test_chain_run(self) -> None:
        req = ChainRunRequest(chain_dsl="spatial:radius=25")
        res = run_chain(req)
        assert res["total_frames"] >= 1
        assert "results" in res

    def test_datagraph_synthesize(self) -> None:
        req = MetricSynthesizeRequest(records=[{"val": 10}, {"val": 20}])
        res = synthesize_data_metrics(req)
        assert res["total_records"] == 2

    def test_datagraph_visualize(self) -> None:
        req = VisualDatagraphRequest(records=[{"val": i} for i in range(5)], title="Parity Test")
        res = visualize_datagraph(req)
        assert res["image_format"] == "png"

    def test_context_visualizer(self) -> None:
        req = VisualDatagraphRequest(records=[{"val": i} for i in range(5)], title="Parity Test")
        res = context_visualizer(req)
        assert res["records_count"] == 5

    def test_governance_check(self) -> None:
        req = GovernanceCheckRequest(name="inspect_status", mutating=False)
        res = check_governance(req)
        assert "verdict" in res

    def test_workflow_endpoints(self) -> None:
        res_inspect = inspect_workflow()
        assert "workflow" in res_inspect or "ecosystem_healthy" in res_inspect or "success" in res_inspect
        req_run = WorkflowRunRequest(smoothing=0.5, fail_fast=True)
        res_run = run_workflow(req_run)
        assert "workflow" in res_run or "ecosystem_healthy" in res_run or "success" in res_run


@pytest.mark.asyncio
class TestStdlibApiServerParity:
    """Verifies that stdlib async HTTP server mirrors all endpoints and domain exception safety."""

    @pytest.fixture
    def server(self) -> XobpmApiServer:
        return XobpmApiServer()

    async def test_health_routes(self, server: XobpmApiServer) -> None:
        for path in ("/api/health", "/health"):
            req = HttpRequest(method="GET", path=path, query={}, headers={}, body=b"")
            res = await server.handle_health(req)
            assert res.status == 200
            data = json.loads(res.body.decode("utf-8"))
            assert data["status"] == "healthy"

    async def test_datagraph_synthesize_route(self, server: XobpmApiServer) -> None:
        payload = json.dumps({"records": [{"metric": 100}, {"metric": 200}]}).encode("utf-8")
        req = HttpRequest(method="POST", path="/api/datagraph/synthesize", query={}, headers={}, body=payload)
        res = await server.handle_datagraph_synthesize(req)
        assert res.status == 200
        data = json.loads(res.body.decode("utf-8"))
        assert data["total_records"] == 2

    async def test_datagraph_visualize_route(self, server: XobpmApiServer) -> None:
        payload = json.dumps({"records": [{"val": i} for i in range(5)], "title": "Stdlib Visualizer"}).encode("utf-8")
        req = HttpRequest(method="POST", path="/api/datagraph/visualize", query={}, headers={}, body=payload)
        res = await server.handle_datagraph_visualize(req)
        assert res.status == 200
        data = json.loads(res.body.decode("utf-8"))
        assert data["image_format"] == "png"

    async def test_governance_check_route(self, server: XobpmApiServer) -> None:
        payload = json.dumps({"name": "inspect_status", "mutating": False}).encode("utf-8")
        req = HttpRequest(method="POST", path="/api/governance/check", query={}, headers={}, body=payload)
        res = await server.handle_governance_check(req)
        assert res.status == 200
        data = json.loads(res.body.decode("utf-8"))
        assert "verdict" in data

    async def test_unknown_knob_returns_422_not_500(self, server: XobpmApiServer) -> None:
        """Domain exception (BoardError/KnobError) must return 422 Unprocessable Entity, not crash with 500."""
        payload = json.dumps({"chain_dsl": "spatial:unknown_knob=999"}).encode("utf-8")
        req = HttpRequest(method="POST", path="/api/chain/resolve", query={}, headers={}, body=payload)
        res = await server.handle_resolve_chain(req)
        # Verify status 422
        assert res.status == 422
        data = json.loads(res.body.decode("utf-8"))
        assert "error" in data


class TestCliSurfaceArgs:
    """Verifies CLI serve subcommand surface options."""

    def test_serve_args_defaults(self) -> None:
        args = ServeArgs()
        assert args.host == "127.0.0.1"
        assert args.port == 8080
        assert args.surface == "auto"

    def test_cli_help_includes_surface(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main(["serve", "--help"])
        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "--surface" in captured.out
