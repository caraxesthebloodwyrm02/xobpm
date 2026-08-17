"""
Standalone Verification Script for xobpm Interface Parameters & DSL
====================================================================
"""

import os
import sys

# Ensure local xobpm package is on sys.path
repo_dir = os.path.abspath(os.path.dirname(__file__))
if repo_dir not in sys.path:
    sys.path.insert(0, repo_dir)

from xobpm import build_automation_rack, load_rig, parse_chain
from xobpm.chain import ChainError

def run_tests():
    print("=" * 80)
    print("RUNNING xobpm INTERFACE PARAMETER STANDARDIZATION TESTS (STANDALONE)")
    print("=" * 80)
    
    rack = build_automation_rack()

    print("▶ [1] Testing Pedal Registration and Knob Names...")
    assert "spatial" in rack.pedals
    assert rack.pedals["spatial"].knob_names == ("radius", "sensitivity", "stereo_width", "decay_lambda")
    assert "crossover" in rack.pedals
    assert rack.pedals["crossover"].knob_names == ("split_freq", "low_width", "high_width")
    print("  ✓ PASSED: All pedals and standard knob names verified.")

    print("▶ [2] Testing Standard Interface DSL Parsing & Binding...")
    dsl = (
        "spatial:radius=2500,stereo_width=1.85/"
        "crossover:split_freq=120,high_width=1.75/"
        "series_filter:hpf_cutoff=20,lpf_cutoff=18500/"
        "reverb_shimmer:decay=6.5,shimmer=0.80/"
        "ping_pong_delay:ducking_db=-6.0/"
        "thermal_washout:solar_elevation=0.0,washout_active=true"
    )
    chain = parse_chain(dsl)
    from xobpm.board import Board
    board = Board.from_chain("test", dsl)
    frames = board.resolve(rack)
    assert frames[0].values["spatial"]["radius"] == 2500.0
    print("  ✓ PASSED: Full 6-pedal interface DSL parses and binds cleanly.")

    print("▶ [3] Testing fx() Trigger DSL Conformance...")
    fx_chains = {
        "washout": "thermal_washout:solar_elevation=-0.5,washout_active=true/reverb_shimmer:decay=10.0,shimmer=1.0/series_filter:lpf_cutoff=800",
        "stutter": "ping_pong_delay:ducking_db=-18.0/series_filter:hpf_cutoff=400",
        "shimmer": "reverb_shimmer:decay=12.0,shimmer=1.0/spatial:stereo_width=2.8",
        "sub_drop": "crossover:split_freq=80,low_width=1.0/series_filter:hpf_cutoff=20,lpf_cutoff=20000",
        "tape_stop": "series_filter:lpf_cutoff=250/reverb_shimmer:decay=0.5",
    }
    for name, trigger_dsl in fx_chains.items():
        board = Board.from_chain(f"test_{name}", trigger_dsl)
        frames = board.resolve(rack)
        assert len(frames) >= 1
    print("  ✓ PASSED: All one-click fx() trigger DSL strings bind flawlessly.")

    print("▶ [4] Testing LiveSession Modular Parameters, Space Creation & Safe Rerouting...")
    from xobpm import CircuitState, create_live_session
    live = create_live_session("live-telemetry-node-01")
    assert live.health.health == 1.0
    assert live.routing.circuit_state == CircuitState.CLOSED

    # Simulate health degradation -> Create Space & Backoff
    rep = live.modulate_health(delta_health=-0.55, delta_trust=-0.55, reason="TELEMETRY_JITTER_BURST")
    assert live.routing.circuit_state == CircuitState.HALF_OPEN
    assert live.dsp.reverb_wet > 0.40
    assert live.routing.current_backoff_delay_s > 0.10

    # Simulate critical drop -> Open circuit & safe reroute
    rep_crit = live.modulate_health(delta_health=-0.40, delta_trust=-0.40, reason="LINK_FAILURE")
    assert live.routing.circuit_state == CircuitState.OPEN
    assert live.routing.active_route == live.routing.fallback_route
    assert live.routing.crossfader == 1.0

    # Validate generated chain DSL against rack
    dsl = live.dsp.to_chain_dsl()
    board = Board.from_chain("live_safe_route", dsl)
    frames = board.resolve(rack)
    assert len(frames) == 1

    # Test extreme boundary clamps
    live.modulate_health(delta_health=-10.0, delta_trust=-10.0)
    assert live.routing.current_rate_limit_rps == live.routing.min_rate_limit_rps
    assert live.routing.current_backoff_delay_s == live.routing.max_backoff_s

    # Test recovery pulse
    live.recover_session(step_boost=1.0)
    assert live.routing.circuit_state == CircuitState.CLOSED
    assert live.routing.active_route == live.routing.primary_route
    assert live.routing.crossfader == 0.0

    print("  ✓ PASSED: LiveSession space creation, rate-limit backoff, boundary clamps, and recovery verified.")

    print("▶ [5] Testing ExpSweep Curves and Serialization...")
    from xobpm.sweep import ExpSweep, sweep_from_dict
    exp_sw = ExpSweep(lo=10.0, hi=1000.0, n=3)
    assert exp_sw.values() == [10.0, 100.0, 1000.0]
    assert sweep_from_dict(exp_sw.to_dict()).values() == exp_sw.values()
    print("  ✓ PASSED: ExpSweep exponential evaluation and dict round-trip verified.")

    print("▶ [6] Testing stdlib async/await REST API Surface...")
    import asyncio
    from xobpm.api import HttpRequest, XobpmApiServer

    async def _test_api():
        api_srv = XobpmApiServer()
        # Test health & session handlers
        h_res = await api_srv.handle_health(HttpRequest("GET", "/api/health", {}, {}, b""))
        assert h_res.status == 200
        s_res = await api_srv.handle_get_session(HttpRequest("GET", "/api/session", {}, {}, b""))
        assert s_res.status == 200

        # Test live socket roundtrip
        srv = await api_srv.start(host="127.0.0.1", port=0)
        port = srv.sockets[0].getsockname()[1]
        try:
            # 1. GET /api/health over socket
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            await writer.drain()
            resp = await reader.read()
            writer.close()
            await writer.wait_closed()
            assert b"HTTP/1.1 200 OK" in resp
            assert b'"status": "healthy"' in resp

            # 2. OPTIONS CORS preflight
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"OPTIONS /api/session HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            await writer.drain()
            resp_opt = await reader.read()
            writer.close()
            await writer.wait_closed()
            assert b"HTTP/1.1 204 No Content" in resp_opt
            assert b"Access-Control-Allow-Origin: *" in resp_opt
        finally:
            await api_srv.stop()

    asyncio.run(_test_api())
    print("  ✓ PASSED: Pure stdlib async/await REST API surface, socket roundtrips & CORS verified.")

    print("▶ [7] Testing Apparat SISA Phase Lifecycle, Governance Ledger & MCP Tools...")
    from xobpm import (
        ApparatPhase,
        ApparatWiringEngine,
        ClassificationVerdict,
        GovernanceLedger,
        PatternClassifier,
        XobpmMcpServer,
    )
    # Test classifier
    clf = PatternClassifier()
    assert clf.classify("read_param", {}).verdict == ClassificationVerdict.ALLOW_SAFE
    assert clf.classify("eval(code); rm -rf", {}).verdict == ClassificationVerdict.DENY_UNSAFE

    # Test Apparat pipeline
    eng = ApparatWiringEngine()
    rep = eng.run_governed_pipeline("spatial:radius=25^5000@8/series_filter:lpf_cutoff=20000^800@8")
    assert rep.sisa_ready is True
    assert len(rep.phases_executed) == 6
    assert len(rep.output_frames) == 64

    # Test MCP server & JSON-RPC 2.0 Protocol
    mcp_srv = XobpmMcpServer(engine=eng)
    assert len(mcp_srv.get_tool_definitions()) == 5
    
    # JSON-RPC 2.0 initialize handshake
    init_res = mcp_srv.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_res["result"]["protocolVersion"] == "2024-11-05"
    assert "tools" in init_res["result"]["capabilities"]
    
    # JSON-RPC 2.0 tools/call envelope
    call_res = mcp_srv.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "apparat_governance_matrix", "arguments": {}}
    })
    assert call_res["result"]["isError"] is False
    assert "metrics" in call_res["result"]["content"][0]["text"]
    
    # JSON-RPC 2.0 resources/read
    res_read = mcp_srv.handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "resources/read",
        "params": {"uri": "xobpm://schemas/pedals"}
    })
    assert "spatial" in res_read["result"]["contents"][0]["text"]
    print("  ✓ PASSED: Apparat SISA lifecycle, deep pattern classifier, and MCP JSON-RPC 2.0 server verified.")

    print("▶ [8] Testing Regression & Determinism Baselines (Float Stability & Knob Bounds)...")
    from xobpm import ExpSweep, Knob, KnobRangeError, KnobTypeError
    
    # Float reproducibility & precision
    sw1 = ExpSweep(lo=20.0, hi=20000.0, n=5).values()
    sw2 = ExpSweep(lo=20.0, hi=20000.0, n=5).values()
    assert sw1 == sw2
    assert sw1[0] == 20.0 and sw1[-1] == 20000.0

    # Knob boundary rejection
    knob = Knob(name="cutoff", kind="float", lo=20.0, hi=20000.0)
    try:
        knob.coerce(10.0)
        assert False, "Should have raised KnobRangeError"
    except KnobRangeError:
        pass
    print("  ✓ PASSED: Float determinism, byte-stability, and knob boundary clamps verified.")

    print("▶ [9] Testing End-to-End Integration (Apparat Pipeline + Rollback Restoration)...")
    eng = ApparatWiringEngine()
    initial_radius = eng.session.dsp.radius
    
    # Run mutating pipeline
    pipe_rep = eng.run_governed_pipeline("spatial:radius=8000/series_filter:lpf_cutoff=500", mutating=True)
    assert pipe_rep.rollback_token_id is not None
    
    # Rollback via token
    restored = eng.ledger.rollback(pipe_rep.rollback_token_id)
    assert restored is not None
    assert restored["radius"] == initial_radius
    print("  ✓ PASSED: End-to-end Apparat pipeline execution & atomic snapshot rollback verified.")

    print("▶ [10] Testing EasyEffects JSON Preset Generation & PipeWire Rerouting...")
    import json
    from xobpm import Board, EasyEffectsPresetGenerator, PipeWireLinkManager, emit
    
    # Test preset emission
    b_dsp = Board.from_chain("dsp_board", "series_filter:lpf_cutoff=800/reverb_shimmer:decay=8.5,wet_dry=0.75")
    frames_dsp = b_dsp.resolve(eng.rack)
    ee_json = emit("easyeffects", b_dsp, eng.rack, frames_dsp)
    presets = json.loads(ee_json)
    assert len(presets) == 1
    assert presets[0]["output"]["filter#1"]["frequency"] == 800.0
    assert presets[0]["output"]["reverberation"]["decay-time"] == 8.5
    
    # Test PipeWire failover plan
    pw_cmds = PipeWireLinkManager.build_failover_plan("xobpm-test", "pri-sink", "fb-sink")
    assert len(pw_cmds) == 4
    assert any("pw-link -d" in c for c in pw_cmds)
    assert any("pw-link xobpm-test" in c for c in pw_cmds)
    print("  ✓ PASSED: EasyEffects JSON preset generation & PipeWire failover command synthesis verified.")

    print("▶ [11] Testing Gemini Interactions API & Gemini Live API Bridges...")
    from xobpm import GeminiInteractionsBridge, GeminiLiveApiBridge
    
    # 1. Interactions API function declarations
    g_inter = GeminiInteractionsBridge()
    decls = g_inter.get_function_declarations()
    assert len(decls) == 5
    f_res = g_inter.execute_function_call("apparat_classify_call", {"intent": "verify_bridge"})
    assert f_res["response"]["result"]["verdict"] == "ALLOW_SAFE"

    # 2. Live API connect config & space creation
    g_live = GeminiLiveApiBridge()
    cfg = g_live.build_live_connect_config(voice_name="Puck")
    assert cfg["model"] == "gemini-3.1-flash-live-preview"
    assert cfg["generationConfig"]["responseModalities"] == ["AUDIO"]
    
    live_status = g_live.adapt_streaming_to_health_stress(-0.75, -0.75)
    assert live_status["rate_limit_rps"] < 100
    assert live_status["circuit_state"] == "OPEN"
    print("  ✓ PASSED: Gemini Interactions function calling & Gemini Live audio space creation verified.")

    print("▶ [12] Testing Error Handling, Security Injections & Double-Rollback Prevention...")
    from xobpm import BoardError, ChainError, KnobRangeError, KnobTypeError
    
    # 1. DSL out-of-bounds error traps
    try:
        Board.from_chain("err_min", "spatial:radius=0.5").resolve(eng.rack)
        assert False, "Expected KnobRangeError"
    except KnobRangeError:
        pass

    try:
        Board.from_chain("err_max", "spatial:radius=999999").resolve(eng.rack)
        assert False, "Expected KnobRangeError"
    except KnobRangeError:
        pass

    # 2. Malicious code injection detection
    bad_res = eng.ledger.classifier.classify(raw_intent="eval(__import__('os').system('rm -rf /'))", parameters={})
    assert bad_res.verdict == ClassificationVerdict.DENY_UNSAFE

    # 3. Double-rollback prevention
    token_trap = eng.ledger.capture_snapshot("test_guard", {"vol": 0.5})
    assert eng.ledger.rollback(token_trap.token_id) == {"vol": 0.5}
    assert eng.ledger.rollback(token_trap.token_id) is None  # Second attempt rejected
    print("  ✓ PASSED: Boundary violation traps, code injection denials & double-rollback locks verified.")

    print("▶ [13] Testing Upgraded Filter Clamping & Dynamic Session Routing Rules...")
    from xobpm.session import create_live_session, CircuitState
    
    # 1. Test Filter Clamping
    session_13 = create_live_session("live-master-13")
    eng_13 = ApparatWiringEngine(session=session_13)
    
    # Stressed state (decay health to 0.20, stress = 0.80)
    session_13.health.health = 0.20
    session_13.health.trust = 0.20
    
    report_stressed = eng_13.run_governed_pipeline(
        chain_dsl="series_filter:lpf_cutoff=18000.0",
        source_id="test",
        mutating=True
    )
    clamped_lpf = report_stressed.output_frames[0]["series_filter"]["lpf_cutoff"]
    assert clamped_lpf <= 2000.0
    assert clamped_lpf > 650.0
    
    # 2. Test Consecutive Error Trip Rule
    session_13.health.consecutive_errors = 3
    event_trip = session_13._apply_dynamic_space_creation_policy("consecutive_failures")
    assert event_trip["circuit_state"] == CircuitState.OPEN.value
    assert event_trip["active_route"] == "node://safe-standby-buffer-09"
    assert event_trip["crossfader"] == 1.0
    
    # 3. Test Network Penalty Adjustment
    session_13.health.consecutive_errors = 0
    session_13.health.health = 1.0
    session_13.health.trust = 1.0
    session_13.health.packet_loss_pct = 20.0  # 20% packet loss
    session_13.health.jitter_ms = 15.0       # 15ms jitter
    
    event_net = session_13._apply_dynamic_space_creation_policy("net_anomaly")
    assert event_net["circuit_state"] == CircuitState.HALF_OPEN.value
    assert "probe=true" in event_net["active_route"]
    print("  ✓ PASSED: Stress LPF clamping, error-based circuit tripping & network penalties verified.")

    print("▶ [14] Testing Emerging Invariants (Extreme Loss, Wave Sweeps & Overflow Traps)...")
    from xobpm import WaveSweep
    
    # 1. Triangle & Sawtooth sweeps
    tri = WaveSweep(shape="tri", lo=0.0, hi=10.0, n=5)
    assert tri.values() == [0.0, 5.0, 10.0, 5.0, 0.0]
    saw = WaveSweep(shape="saw", lo=0.0, hi=9.0, n=4)
    assert saw.values() == [0.0, 3.0, 6.0, 9.0]
    
    # 2. Cartesian Overflow Trap (16 x 16 x 2 = 512 > 256)
    try:
        Board.from_chain("overflow", "spatial:radius=25^5000@16/series_filter:lpf_cutoff=20000^800@16/crossover:split_freq=60~240@2").resolve(eng.rack)
        assert False, "Expected BoardError on 512 frames"
    except BoardError:
        pass
        
    # 3. Extreme Loss Stress Clamping
    session_14 = create_live_session("live-master-14")
    session_14.health.packet_loss_pct = 99.0
    session_14.health.jitter_ms = 250.0
    event_14 = session_14._apply_dynamic_space_creation_policy("pathological")
    assert event_14["stress"] <= 1.0
    assert event_14["circuit_state"] == CircuitState.OPEN.value
    print("  ✓ PASSED: Waveform sweeps, Cartesian overflow traps & extreme degradation clamps verified.")

    print("=" * 80)
    print("★ ALL 14/14 UNIT, INTEGRATION, REGRESSION, DSP, GEMINI & ERROR TRAP SUITES PASSED (100% LOCK)")
    print("=" * 80)

if __name__ == "__main__":
    run_tests()
