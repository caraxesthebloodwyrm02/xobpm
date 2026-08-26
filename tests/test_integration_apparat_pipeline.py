"""
End-to-End Integration Test Suite for Apparat Governance, Live Session, and MCP API
===================================================================================
"""

import json

import pytest

from xobpm import (
    ApparatWiringEngine,
    GovernanceLedger,
    HttpRequest,
    XobpmApiServer,
    XobpmMcpServer,
    build_automation_rack,
    create_live_session,
)


@pytest.mark.asyncio
async def test_full_governed_api_pipeline_integration() -> None:
    """Tests the entire flow from REST API request to Apparat SISA phase execution and rollback."""
    rack = build_automation_rack()
    session = create_live_session("integration-master-01")
    ledger = GovernanceLedger()
    engine = ApparatWiringEngine(rack=rack, session=session, ledger=ledger)
    server = XobpmApiServer(rack=rack, session=session)
    server.engine = engine
    server.ledger = ledger
    server.mcp = XobpmMcpServer(engine=engine)

    # 1. Inspect initial liveness & session gauges
    h_res = await server.handle_health(HttpRequest("GET", "/api/health", {}, {}, b""))
    assert h_res.status == 200
    h_data = json.loads(h_res.body.decode("utf-8"))
    assert h_data["status"] == "healthy"

    # 2. Mutating pipelines require approval before quantization or completion.
    req_body = json.dumps({
        "chain_dsl": "spatial:radius=25^5000@4/series_filter:lpf_cutoff=20000^800@4",
        "source_id": "operator://console",
        "mutating": True,
    }).encode("utf-8")

    pipe_res = await server.handle_governance_pipeline(HttpRequest("POST", "/api/governance/pipeline", {}, {}, req_body))
    assert pipe_res.status == 200
    pipe_data = json.loads(pipe_res.body.decode("utf-8"))

    assert pipe_data["sisa_ready"] is False
    assert pipe_data["governance"]["verdict"] == "HITL_REQUIRED"
    assert pipe_data["phases_executed"] == ["initiate"]
    assert pipe_data["output_frames"] == []
    assert pipe_data["audit_hash"] == ""
    assert pipe_data["phases_executed"][0] == "initiate"
    assert pipe_data["rollback_token_id"] is not None

    token_id = pipe_data["rollback_token_id"]

    approved = ledger.approve_hitl(pipe_data["governance"]["call_id"])
    assert approved is not None
    assert pipe_data["governance"]["call_id"] not in ledger.pending_hitl_queue

    # 3. Verify governance matrix reflects the pending mutation snapshot.
    mat_res = await server.handle_governance_matrix(HttpRequest("GET", "/api/governance/matrix", {}, {}, b""))
    assert mat_res.status == 200
    mat_data = json.loads(mat_res.body.decode("utf-8"))
    assert mat_data["metrics"]["active_snapshots"] >= 1

    # 4. Execute Rollback via API
    rbk_body = json.dumps({"token_id": token_id}).encode("utf-8")
    rbk_res = await server.handle_governance_rollback(HttpRequest("POST", "/api/governance/rollback", {}, {}, rbk_body))
    assert rbk_res.status == 200
    rbk_data = json.loads(rbk_res.body.decode("utf-8"))
    assert rbk_data["status"] == "ROLLED_BACK"
    assert rbk_data["token_id"] == token_id


@pytest.mark.asyncio
async def test_mcp_tool_dispatch_and_circuit_breaker_integration() -> None:
    """Tests MCP tool invocations driving live session circuit breaker and health decay."""
    mcp = XobpmMcpServer()

    # 1. MCP tool classify call
    classify_res = mcp.handle_tool_call(
        "apparat_classify_call",
        {"intent": "trip_breaker_for_failover", "mutating": True, "source_id": "operator://console"}
    )
    assert classify_res["verdict"] == "HITL_REQUIRED"
    assert classify_res["reversibility"] == "REVERSIBLE_WITH_SNAPSHOT"

    # 2. Modulate health to critical and verify circuit trips
    mcp.engine.session.modulate_health(delta_health=-0.90, delta_trust=-0.90, reason="CRITICAL_INGRESS_DROP")
    assert mcp.engine.session.routing.circuit_state.value == "OPEN"
    assert mcp.engine.session.routing.active_route == mcp.engine.session.routing.fallback_route

    # 3. Query governance matrix tool
    matrix_res = mcp.handle_tool_call("apparat_governance_matrix", {})
    assert "metrics" in matrix_res
    assert "recent_audit_log" in matrix_res
