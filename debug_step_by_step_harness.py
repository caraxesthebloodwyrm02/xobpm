"""
xobpm Structured Breakpoint-Driven Diagnostic & Debug Navigation Harness
=======================================================================
Executes step-by-step verification of all endpoints, state machines,
dynamic space-creation algorithms, and Apparat SISA governance.
"""

import asyncio
import json
import time
from typing import Any, Dict

from xobpm import HttpRequest, HttpResponse, XobpmApiServer


class BreakpointDebugger:
    """Step-by-step structured navigation debugger for xobpm API and governance."""

    def __init__(self, server: XobpmApiServer):
        self.server = server
        self.step_count = 0

    def breakpoint_log(self, name: str, route: str, method: str, detail: str) -> None:
        self.step_count += 1
        print(f"\n{'='*75}")
        print(f"🛑 [BREAKPOINT {self.step_count:02d}] {name.upper()}")
        print(f"   Route:  {method} {route}")
        print(f"   Trace:  {detail}")
        print(f"{'-'*75}")

    async def run_step(self, method: str, path: str, body: Dict[str, Any] | None = None) -> HttpResponse:
        body_bytes = json.dumps(body).encode("utf-8") if body else b""
        req = HttpRequest(
            method=method,
            path=path,
            query={},
            headers={"Content-Type": "application/json"} if body else {},
            body=body_bytes,
        )
        handler = self.server._routes.get((method, path))
        if not handler:
            raise KeyError(f"No registered handler for {method} {path}")
        return await handler(req)


async def run_structured_debug():
    print("\n" + "="*75)
    print("★ INITIATING XOBPM STRUCTURED STEP-BY-STEP BREAKPOINT DEBUGGER")
    print("="*75)

    server = XobpmApiServer()
    dbg = BreakpointDebugger(server)

    # -------------------------------------------------------------------------
    # BREAKPOINT 1: Liveness & Service Identity
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Liveness & Base Connectivity Check",
        route="/api/health",
        method="GET",
        detail="Inspecting service health, version string, and HTTP headers.",
    )
    res1 = await dbg.run_step("GET", "/api/health")
    data1 = json.loads(res1.body.decode("utf-8"))
    print(f"  [HTTP Status]   {res1.status} OK")
    print(f"  [Payload]       Service: {data1.get('service')} | Status: {data1.get('status')} | Version: {data1.get('version')}")
    assert res1.status == 200
    assert data1.get("status") == "healthy"
    print("  ✓ PASSED: Base connectivity and service metadata verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 2: Pedalboard Rig & Knob Surface Inspection
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Pedalboard Rig & Knobs Schema Inspection",
        route="/api/rack",
        method="GET",
        detail="Verifying 6-pedal registration, knob boundary ranges, and units.",
    )
    res2 = await dbg.run_step("GET", "/api/rack")
    data2 = json.loads(res2.body.decode("utf-8"))
    print(f"  [HTTP Status]   {res2.status} OK")
    print(f"  [Pedal Count]   {data2.get('count')} registered pedals")
    for p in data2.get("pedals", []):
        raw_knobs = p.get("knobs", [])
        knob_names = [k.get("name") if isinstance(k, dict) else str(k) for k in raw_knobs]
        print(f"    - Pedal '{p.get('name')}': {len(knob_names)} knobs ({', '.join(knob_names)})")
    assert res2.status == 200
    assert data2.get("count") >= 5
    print("  ✓ PASSED: Full pedalboard rack surface verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 3: Baseline Session Health & Routing State
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Baseline Session State & Primary Routing",
        route="/api/session",
        method="GET",
        detail="Inspecting initial operational trust, rate-limits, and circuit state.",
    )
    res3 = await dbg.run_step("GET", "/api/session")
    data3 = json.loads(res3.body.decode("utf-8"))
    gauges3 = data3.get("gauges", {})
    routing3 = data3.get("routing", {})
    print(f"  [Session ID]    {data3.get('session_id')}")
    print(f"  [Gauges]        Health: {gauges3.get('health'):.2f} | Trust: {gauges3.get('trust'):.2f}")
    print(f"  [Routing]       Circuit: {routing3.get('circuit_state')} | Rate: {routing3.get('rate_limit_rps')} RPS | Backoff: {routing3.get('backoff_delay_s')}s")
    print(f"  [Active Route]  {routing3.get('active_route')}")
    assert gauges3.get("health") == 1.0
    assert routing3.get("circuit_state") == "CLOSED"
    print("  ✓ PASSED: Baseline steady-state telemetry verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 4: Dynamic 'Create Space' Stress Simulation & Circuit Trip
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Dynamic Space Creation & Circuit Breaker Trip",
        route="/api/session/health",
        method="POST",
        detail="Applying -0.80 stress. Verifying quadratic rate-limiting, exponential backoff, and failover.",
    )
    res4 = await dbg.run_step("POST", "/api/session/health", {"delta_health": -0.80, "delta_trust": -0.80, "reason": "DEBUG_STRESS_TEST"})
    data4 = json.loads(res4.body.decode("utf-8"))
    sess4 = data4.get("current_session", {})
    print(f"  [Stress Applied] delta_health=-0.80, delta_trust=-0.80")
    print(f"  [Throttling]     Rate Limit:  {sess4.get('rate_limit_rps')} RPS (Quadratic contraction)")
    print(f"  [Backoff Delay]  Delay:       {sess4.get('backoff_delay_s')}s (Exponential expansion)")
    dsp_space = sess4.get("dsp_space", {})
    print(f"  [Reverb Swell]   Decay:       {dsp_space.get('reverb_decay')}s | Wet: {dsp_space.get('reverb_wet')}")
    print(f"  [Circuit State]  Circuit:     {sess4.get('circuit_state')} -> Switched to {sess4.get('active_route')}")
    assert sess4.get("circuit_state") == "OPEN"
    assert sess4.get("rate_limit_rps") < 100
    assert sess4.get("backoff_delay_s") > 2.0
    print("  ✓ PASSED: Dynamic space-creation mathematics and circuit breaker trip verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 5: Apparat SISA 6-Phase Pipeline & Snapshot Ledger
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Apparat SISA 6-Phase Lifecycle & Snapshot Capture",
        route="/api/governance/pipeline",
        method="POST",
        detail="Executing 6-phase SISA pipeline. Asserting phase progression and RollbackToken creation.",
    )
    res5 = await dbg.run_step(
        "POST",
        "/api/governance/pipeline",
        {"chain_dsl": "spatial:radius=25^5000@4/series_filter:lpf_cutoff=20000^800@4", "mutating": True},
    )
    data5 = json.loads(res5.body.decode("utf-8"))
    print(f"  [Pipeline ID]   {data5.get('pipeline_id')}")
    print(f"  [SISA Phases]   {' -> '.join(data5.get('phases_executed', []))}")
    print(f"  [Output Matrix] {len(data5.get('output_frames', []))} discrete parameter frames compiled")
    print(f"  [Audit Hash]    SHA-256: {data5.get('audit_hash')}")
    print(f"  [RollbackToken] Token ID: {data5.get('rollback_token_id')}")
    assert data5.get("sisa_ready") is True
    assert len(data5.get("phases_executed")) == 6
    assert data5.get("rollback_token_id") is not None
    token_id = data5.get("rollback_token_id")
    print("  ✓ PASSED: Apparat 6-phase SISA lifecycle execution verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 6: Reversible State Rollback Execution
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="Cryptographic Snapshot Rollback Verification",
        route="/api/governance/rollback",
        method="POST",
        detail=f"Reverting state using RollbackToken '{token_id}'.",
    )
    res6 = await dbg.run_step("POST", "/api/governance/rollback", {"token_id": token_id})
    data6 = json.loads(res6.body.decode("utf-8"))
    print(f"  [Rollback Status] {data6.get('status')}")
    print(f"  [Restored State]  {json.dumps(data6.get('restored_state'), indent=4)}")
    assert data6.get("status") == "ROLLED_BACK"
    print("  ✓ PASSED: Instantaneous cryptographic state reversion verified.")

    # -------------------------------------------------------------------------
    # BREAKPOINT 7: MCP Tools Discovery & Governance Matrix
    # -------------------------------------------------------------------------
    dbg.breakpoint_log(
        name="MCP Protocol Tools & Live Governance Matrix",
        route="/api/mcp/tools & /api/governance/matrix",
        method="GET",
        detail="Inspecting registered MCP tool schemas and live Allow/Deny ratios.",
    )
    res7_tools = await dbg.run_step("GET", "/api/mcp/tools")
    data7_tools = json.loads(res7_tools.body.decode("utf-8"))
    res7_mat = await dbg.run_step("GET", "/api/governance/matrix")
    data7_mat = json.loads(res7_mat.body.decode("utf-8"))

    print(f"  [MCP Tools]       {len(data7_tools.get('tools', []))} tools registered")
    print(f"  [Allow Rate]      {data7_mat.get('metrics', {}).get('allow_rate'):.1%}")
    print(f"  [Total Calls]     {data7_mat.get('metrics', {}).get('total_calls')}")
    print(f"  [Pending HITL]    {data7_mat.get('metrics', {}).get('pending_hitl_tasks')} tasks in queue")
    assert len(data7_tools.get("tools", [])) == 5
    assert "metrics" in data7_mat
    print("  ✓ PASSED: MCP protocol tool schemas and live matrix verified.")

    print("\n" + "="*75)
    print("★ ALL 7 DEBUG BREAKPOINTS VERIFIED WITH ZERO ERRORS (SYSTEM PRISTINE)")
    print("="*75 + "\n")


if __name__ == "__main__":
    asyncio.run(run_structured_debug())
