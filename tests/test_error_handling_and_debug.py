"""
Comprehensive Error-Handling, Failure Edge Cases & Diagnostic Debug Test Suite
=============================================================================
Tests system resilience against malformed DSL, out-of-bounds parameters,
untrusted security injections, JSON-RPC protocol errors, HTTP bad requests,
and invalid rollback token reuse.
"""

import json

import pytest

from xobpm import (
    Board,
    BoardError,
    ChainError,
    CircuitState,
    ClassificationVerdict,
    GovernanceLedger,
    HttpRequest,
    KnobRangeError,
    KnobTypeError,
    LinearSweep,
    PatternClassifier,
    PedalError,
    ReversibilityLevel,
    SweepError,
    WaveSweep,
    XobpmApiServer,
    XobpmMcpServer,
    build_automation_rack,
    create_live_session,
    parse_chain,
)


class TestDslErrorHandling:
    """Validates DSL parsing errors, unknown pedals, invalid knob names, and boundary violations."""

    def setup_method(self) -> None:
        self.rack = build_automation_rack()

    def test_malformed_chain_syntax(self) -> None:
        with pytest.raises(ChainError):
            parse_chain("spatial:::invalid")

    def test_unknown_pedal_resolution(self) -> None:
        # Resolution is a Rack concern, so this surfaces as PedalError — the same
        # layer (and the same exception) as test_unknown_knob_resolution below.
        # PedalError and BoardError are sibling ValueErrors, not parent/child.
        board = Board.from_chain("test_unknown", "non_existent_pedal:knob=10")
        with pytest.raises(PedalError) as exc:
            board.resolve(self.rack)
        assert "no pedal named 'non_existent_pedal'" in str(exc.value)

    def test_unknown_knob_resolution(self) -> None:
        board = Board.from_chain("test_knob", "spatial:bogus_knob=50")
        with pytest.raises(PedalError) as exc:
            board.resolve(self.rack)
        assert "has no knob 'bogus_knob'" in str(exc.value)

    def test_knob_below_minimum(self) -> None:
        board = Board.from_chain("test_min", "spatial:radius=0.5")  # lo is 10.0m
        with pytest.raises(KnobRangeError) as exc:
            board.resolve(self.rack)
        assert "below minimum" in str(exc.value)

    def test_knob_above_maximum(self) -> None:
        board = Board.from_chain("test_max", "spatial:radius=999999")  # hi is 10000.0m
        with pytest.raises(KnobRangeError) as exc:
            board.resolve(self.rack)
        assert "above maximum" in str(exc.value)

    def test_knob_type_coercion_failure(self) -> None:
        board = Board.from_chain("test_type", "spatial:radius=not_a_number")
        with pytest.raises(KnobTypeError):
            board.resolve(self.rack)

    def test_sweep_step_limit_exceeded(self) -> None:
        # Exceeds max_frames. Per the "refuse, don't truncate" invariant the
        # message must carry the real frame count and the contributing axes,
        # so assert those rather than a bare phrase.
        board = Board.from_chain("test_limit", "spatial:radius=25~1000@500", max_frames=64)
        with pytest.raises(BoardError) as exc:
            board.resolve(self.rack)
        message = str(exc.value)
        assert "over max_frames=64" in message
        assert "resolves to 500 frames" in message
        assert "spatial.radius=500" in message

    def test_sweep_invalid_step_count(self) -> None:
        with pytest.raises(SweepError):
            LinearSweep(lo=10.0, hi=100.0, n=0).values()


class TestApparatSecurityAndGovernanceFails:
    """Validates deep pattern classification on malicious payloads, depth limits, and double rollback attacks."""

    def test_malicious_code_injection_denied(self) -> None:
        clf = PatternClassifier()
        verdict_res = clf.classify(
            raw_intent="eval(import('os').system('rm -rf /'))",
            parameters={"cmd": "drop tables"},
            source_id="untrusted://attacker",
        )
        assert verdict_res.verdict == ClassificationVerdict.DENY_UNSAFE
        assert verdict_res.reversibility == ReversibilityLevel.IRREVERSIBLE_DENIED

    def test_excessive_recursion_depth_denied(self) -> None:
        clf = PatternClassifier(max_depth=3)
        res = clf.classify(
            raw_intent="recursive_call",
            parameters={},
            depth=10,  # exceeds max_depth=3
        )
        assert res.verdict == ClassificationVerdict.DENY_UNSAFE
        assert any("exceeds safety threshold" in r for r in res.reasons)

    def test_untrusted_source_forces_hitl(self) -> None:
        clf = PatternClassifier()
        res = clf.classify(
            raw_intent="read_parameters",
            parameters={},
            source_id="external://anonymous_client",
        )
        assert res.verdict == ClassificationVerdict.HITL_REQUIRED
        assert not res.recognition.is_trusted

    def test_double_rollback_attack_prevention(self) -> None:
        ledger = GovernanceLedger()
        state = {"cutoff": 1000.0}
        token = ledger.capture_snapshot("filter", state)
        assert token.token_id in ledger.snapshots

        # First rollback succeeds
        restored1 = ledger.rollback(token.token_id)
        assert restored1 == state

        # Second rollback attempt on same token MUST fail (reverted token invalidated)
        restored2 = ledger.rollback(token.token_id)
        assert restored2 is None

    def test_invalid_rollback_token(self) -> None:
        ledger = GovernanceLedger()
        assert ledger.rollback("non_existent_token_999") is None

    def test_dynamic_filter_clamping_on_high_stress(self) -> None:
        from xobpm.apparat_bridge import ApparatWiringEngine
        from xobpm.session import create_live_session

        session = create_live_session("live-master-99")
        engine = ApparatWiringEngine(session=session)

        # 1. Steady state (zero stress): LPF cutoff should not be clamped
        report_normal = engine.run_governed_pipeline(
            chain_dsl="series_filter:lpf_cutoff=18000.0",
            source_id="operator://console",
            mutating=False,
        )
        assert report_normal.output_frames[0]["series_filter"]["lpf_cutoff"] == 18000.0

        # 2. Stress active (decay health to 0.20, stress = 0.80)
        session.health.health = 0.20
        session.health.trust = 0.20

        report_stressed = engine.run_governed_pipeline(
            chain_dsl="series_filter:lpf_cutoff=18000.0",
            source_id="operator://console",
            mutating=False,
        )
        # Expected max allowed LPF around: 18500 * exp(-2.8 * 0.8) = 1969.5
        clamped_lpf = report_stressed.output_frames[0]["series_filter"]["lpf_cutoff"]
        assert clamped_lpf <= 2000.0
        assert clamped_lpf > 650.0

    def test_session_routing_rules_and_network_penalties(self) -> None:
        from xobpm.session import CircuitState, create_live_session

        session = create_live_session("live-master-routing-test")

        # 1. Base healthy status
        event_1 = session._apply_dynamic_space_creation_policy("steady")
        assert event_1["circuit_state"] == CircuitState.CLOSED.value
        assert event_1["active_route"] == "node://edge-audio-ingress-01"
        assert event_1["crossfader"] == 0.0

        # 2. Consecutive error hard trip (errors >= 3)
        session.health.consecutive_errors = 3
        event_2 = session._apply_dynamic_space_creation_policy("err_trip")
        assert event_2["circuit_state"] == CircuitState.OPEN.value
        assert event_2["active_route"] == "node://safe-standby-buffer-09"
        assert event_2["crossfader"] == 1.0

        # Reset errors
        session.health.consecutive_errors = 0

        # 3. Network penalty: High packet loss (10.0%) and high jitter (15.0ms)
        # Should increase stress and cause a Half-Open routing state
        session.health.health = 1.0
        session.health.trust = 1.0
        session.health.packet_loss_pct = 10.0
        session.health.jitter_ms = 15.0

        session._apply_dynamic_space_creation_policy("net_degrade")
        # Stress increases by net_penalty = (10/10)*0.2 + (15-5)/20 * 0.1 = 0.2 + 0.05 = 0.25
        # 0.25 is below 0.35, let's increase packet loss to 20% to get 0.4 stress
        session.health.packet_loss_pct = 20.0
        # penalty = (20/10)*0.2 + (15-5)/20 * 0.1 = 0.4 + 0.05 = 0.45
        event_4 = session._apply_dynamic_space_creation_policy("net_degrade_high")
        assert event_4["circuit_state"] == CircuitState.HALF_OPEN.value
        assert "probe=true" in event_4["active_route"]


class TestHttpAndJsonRpcProtocolErrors:
    """Validates HTTP status codes, malformed JSON handling, and JSON-RPC 2.0 error specifications."""

    @pytest.mark.asyncio
    async def test_malformed_json_request_body(self) -> None:
        server = XobpmApiServer()
        req = HttpRequest(
            method="POST",
            path="/api/session/health",
            query={},
            headers={"Content-Type": "application/json"},
            body=b"{ invalid_json ... ",
        )
        res = await server.handle_modulate_health(req)
        assert res.status == 400
        data = json.loads(res.body.decode("utf-8"))
        assert "error" in data

    @pytest.mark.asyncio
    async def test_missing_required_parameters(self) -> None:
        server = XobpmApiServer()
        req = HttpRequest(
            method="POST",
            path="/api/mcp/call",
            query={},
            headers={"Content-Type": "application/json"},
            body=b'{"arguments": {}}',  # missing 'name'
        )
        res = await server.handle_mcp_call(req)
        assert res.status == 400
        data = json.loads(res.body.decode("utf-8"))
        assert "missing 'name'" in data["error"]

    def test_jsonrpc_method_not_found(self) -> None:
        mcp = XobpmMcpServer()
        req_msg = {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "non_existent_mcp_method",
            "params": {},
        }
        res_msg = mcp.handle_jsonrpc_message(req_msg)
        assert res_msg is not None
        assert res_msg["id"] == 42
        assert "error" in res_msg
        assert res_msg["error"]["code"] == -32601  # Method not found

    def test_jsonrpc_unknown_tool_call(self) -> None:
        mcp = XobpmMcpServer()
        req_msg = {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {"name": "ghost_tool", "arguments": {}},
        }
        res_msg = mcp.handle_jsonrpc_message(req_msg)
        assert res_msg is not None
        assert res_msg["id"] == 101
        assert "error" in res_msg
        assert res_msg["error"]["code"] == -32602  # Invalid params


class TestExtremeNetworkDegradationInvariants:
    """Validates mathematical clamps under pathological network conditions."""

    def test_extreme_packet_loss_clamps_stress_to_one(self) -> None:
        session = create_live_session("test-extreme-loss")
        session.health.packet_loss_pct = 95.0  # Pathological loss
        session.health.jitter_ms = 250.0       # Severe jitter

        event = session._apply_dynamic_space_creation_policy("extreme_loss")

        # Stress must never exceed 1.0
        assert event["stress"] <= 1.0
        assert event["circuit_state"] == CircuitState.OPEN.value
        assert event["active_route"] == session.routing.fallback_route
        assert session.routing.current_rate_limit_rps >= session.routing.min_rate_limit_rps

    def test_overshooting_recovery_pulse_clamped(self) -> None:
        session = create_live_session("test-recovery-overshoot")
        session.health.health = 0.90
        session.health.trust = 0.90

        # Recover with +0.50 (would reach 1.40 without clamp)
        session.recover_session(step_boost=0.50)

        assert session.health.health == 1.0
        assert session.health.trust == 1.0
        assert session.routing.circuit_state == CircuitState.CLOSED
        assert session.routing.current_backoff_delay_s == 0.0


class TestWaveformSweepMathematicalConformance:
    """Validates triangle and sawtooth periodic waveform sweeps."""

    def test_triangle_wave_sweep_symmetry(self) -> None:
        # A WaveSweep samples exactly one period across n points, exclusive of
        # the repeat — phase is i/n, not i/(n-1). With n=5 the peak therefore
        # falls *between* samples 2 and 3 rather than landing on one, so the
        # symmetry to assert is the mirroring either side of it.
        tri = WaveSweep(shape="tri", lo=0.0, hi=10.0, n=5)
        vals = tri.values()
        assert len(vals) == 5
        assert vals == [0.0, 4.0, 8.0, 8.0, 4.0]
        assert vals[0] == 0.0        # starts at lo
        assert vals[2] == vals[3]    # the two samples flanking the peak match
        assert vals[1] == vals[4]    # and so does the next pair out

    def test_sawtooth_wave_sweep_ramp(self) -> None:
        # Same period semantics: the ramp climbs in equal steps and stops one
        # step short of hi, because hi is the repeat point — sampling it would
        # duplicate the next period's opening value.
        saw = WaveSweep(shape="saw", lo=0.0, hi=9.0, n=4)
        vals = saw.values()
        assert len(vals) == 4
        assert vals == [0.0, 2.25, 4.5, 6.75]
        assert vals[0] == 0.0
        steps = [round(b - a, 6) for a, b in zip(vals[:-1], vals[1:], strict=True)]
        assert steps == [2.25, 2.25, 2.25]   # monotonic, evenly spaced

    def test_invalid_wave_shape_raises_error(self) -> None:
        with pytest.raises(SweepError, match="unknown wave shape"):
            WaveSweep(shape="square", lo=0.0, hi=1.0, n=4)


class TestCartesianCombinatorialOverflowTraps:
    """Guarantees that oversized multi-pedal sweeps fail fast with BoardError."""

    def test_cartesian_overflow_rejection(self) -> None:
        rack = build_automation_rack()
        # 16 x 16 x 2 = 512 frames (exceeds DEFAULT_MAX_FRAMES = 256)
        oversized_dsl = (
            "spatial:radius=25^5000@16/"
            "series_filter:lpf_cutoff=20000^800@16/"
            "crossover:split_freq=60~240@2"
        )
        board = Board.from_chain("overflow_board", oversized_dsl)

        with pytest.raises(BoardError, match="resolves to 512 frames"):
            board.resolve(rack)

    def test_exact_boundary_limit_resolves(self) -> None:
        rack = build_automation_rack()
        # 16 x 16 = 256 frames (exact limit)
        exact_dsl = "spatial:radius=25^5000@16/series_filter:lpf_cutoff=20000^800@16"
        board = Board.from_chain("exact_board", exact_dsl)

        frames = board.resolve(rack)
        assert len(frames) == 256
