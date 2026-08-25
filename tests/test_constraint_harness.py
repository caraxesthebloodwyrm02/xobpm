"""Unit tests for xobpm.constraint_harness.

Defines the TDD specifications for testing API framework compliance, resource
boundaries, safety guardrails, and data analysis parity.
"""

from __future__ import annotations

from xobpm.constraint_harness import ConstraintHarness


def test_harness_initialization() -> None:
    harness = ConstraintHarness()
    assert harness.max_frames_limit == 256
    assert harness.default_timeout_ms == 100.0


def test_harness_evaluates_chain_resolution_parity() -> None:
    harness = ConstraintHarness()
    chain_dsl = "spatial:radius=25^500@2/crossover:split_freq=120"

    result = harness.verify_chain_resolution(chain_dsl)
    assert result.is_equivalent
    assert result.stdlib_frames_count == result.fastapi_frames_count
    assert result.stdlib_frames_count == 2


def test_harness_detects_invalid_chain_rejection_parity() -> None:
    harness = ConstraintHarness()
    invalid_dsl = "invalid_pedal:bad_arg=abc((("

    result = harness.verify_chain_resolution(invalid_dsl)
    assert result.stdlib_rejected
    assert result.fastapi_rejected
    assert result.stdlib_status_code == 422 or result.stdlib_status_code == 400
    assert result.fastapi_status_code == 422


def test_harness_verifies_governance_policy_guardrails() -> None:
    harness = ConstraintHarness()

    # Test reading endpoint (allow_safe)
    read_result = harness.verify_governance_check("inspect_status", mutating=False)
    assert read_result.stdlib_verdict == "ALLOW_SAFE"
    assert read_result.fastapi_verdict == "ALLOW_SAFE"

    # Test mutating endpoint (hitl_required or deny_unsafe)
    mutate_result = harness.verify_governance_check("apply_pedal", mutating=True)
    assert mutate_result.stdlib_verdict in ["HITL_REQUIRED", "DENY_UNSAFE"]
    assert mutate_result.fastapi_verdict in ["HITL_REQUIRED", "DENY_UNSAFE"]


def test_harness_data_synthesis_and_sisa_compliance() -> None:
    harness = ConstraintHarness()
    telemetry_data = [
        {"step": 1, "cpu": 10, "mem": 20},
        {"step": 2, "cpu": 15, "mem": 25},
        {"step": 3, "cpu": 90, "mem": 80},  # spike
    ]

    result = harness.verify_data_synthesis(telemetry_data)
    assert result.health_index >= 0.0
    assert result.health_index <= 1.0
    assert "cpu" in result.dimensions
    assert "mem" in result.dimensions
    assert result.has_valid_plots
