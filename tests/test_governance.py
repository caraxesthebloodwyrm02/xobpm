"""
Test suite for xobpm Governance, Deep Pattern Classification, and Apparat MCP Bridge
====================================================================================
"""

from xobpm import (
    ApparatPhase,
    ApparatWiringEngine,
    ClassificationVerdict,
    GovernanceLedger,
    PatternClassifier,
    ReversibilityLevel,
    XobpmMcpServer,
)


class TestGovernanceAndClassification:
    """Validates deep pattern analysis, allow/deny verdicts, and HITL reversible scopes."""

    def test_read_only_intent_yields_allow_safe(self) -> None:
        classifier = PatternClassifier()
        res = classifier.classify(
            raw_intent="inspect_parameters",
            parameters={"target": "spatial"},
            source_id="operator://console",
        )
        assert res.verdict == ClassificationVerdict.ALLOW_SAFE
        assert res.reversibility == ReversibilityLevel.DETERMINISTIC_INVERTIBLE
        assert res.recognition.confidence == 1.0
        assert res.recognition.noise_metric < 0.75

    def test_dangerous_shell_injection_denied(self) -> None:
        classifier = PatternClassifier()
        res = classifier.classify(
            raw_intent="run_script; rm -rf /",
            parameters={},
            source_id="untrusted://client",
        )
        assert res.verdict == ClassificationVerdict.DENY_UNSAFE
        assert any("prohibited" in r.lower() or "injection" in r.lower() for r in res.reasons)

    def test_recursion_depth_limit_denies_autonomous_loops(self) -> None:
        classifier = PatternClassifier(max_depth=4)
        res = classifier.classify(
            raw_intent="recursive_re_eval",
            parameters={"step": 6},
            depth=6,
        )
        assert res.verdict == ClassificationVerdict.DENY_UNSAFE
        assert any("depth" in r.lower() for r in res.reasons)

    def test_mutating_intent_routes_to_hitl_with_reversible_snapshot(self) -> None:
        ledger = GovernanceLedger()
        initial_state = {"radius": 2500.0, "decay": 2.4}

        res = ledger.process_and_journal(
            raw_intent="mutate_filter_cutoff",
            parameters={"lpf_cutoff": 800.0},
            current_state=initial_state,
            mutating=True,
        )
        assert res.verdict == ClassificationVerdict.HITL_REQUIRED
        assert res.rollback_token is not None
        assert res.rollback_token.token_id in ledger.snapshots
        assert res.call_id in ledger.pending_hitl_queue

        # Approve HITL
        approved = ledger.approve_hitl(res.call_id)
        assert approved is not None
        assert res.call_id not in ledger.pending_hitl_queue

        # Execute rollback
        restored = ledger.rollback(res.rollback_token.token_id)
        assert restored == initial_state

        # Rollback again is blocked
        assert ledger.rollback(res.rollback_token.token_id) is None


class TestApparatWiringAndMCP:
    """Validates Apparat SISA phase execution and MCP tool interfaces."""

    def test_apparat_pipeline_executes_all_6_phases(self) -> None:
        engine = ApparatWiringEngine()
        report = engine.run_governed_pipeline(
            chain_dsl="spatial:radius=25^5000@8/series_filter:lpf_cutoff=20000^800@8",
            mutating=False,
        )
        assert report.sisa_ready is True
        assert report.phases_executed == [
            ApparatPhase.INITIATE,
            ApparatPhase.QUANTIZE,
            ApparatPhase.FILTER,
            ApparatPhase.SCALE,
            ApparatPhase.RENDER,
            ApparatPhase.COMPLETE,
        ]
        assert len(report.output_frames) == 64
        assert len(report.audit_hash) == 64

    def test_mcp_tool_definitions_and_dispatch(self) -> None:
        mcp = XobpmMcpServer()
        tools = mcp.get_tool_definitions()
        assert len(tools) == 12
        names = {t["name"] for t in tools}
        assert "apparat_classify_call" in names
        assert "apparat_execute_pipeline" in names
        assert "apparat_hitl_decision" in names
        assert "apparat_rollback" in names
        assert "apparat_governance_matrix" in names
        assert "apparat_temporal_context" in names
        assert "apparat_named_call" in names
        assert "xobpm_resolve_intent" in names

        # Classify tool call
        res = mcp.handle_tool_call("apparat_classify_call", {"intent": "get_state"})
        assert res["verdict"] == "ALLOW_SAFE"

        # Governance matrix tool call
        matrix = mcp.handle_tool_call("apparat_governance_matrix", {})
        assert "metrics" in matrix
        assert "allow_rate" in matrix["metrics"]
