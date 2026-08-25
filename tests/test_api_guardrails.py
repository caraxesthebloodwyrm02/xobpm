"""Unit tests for xobpm.guardrails (API-scoped safeguards)."""

from __future__ import annotations

import pytest

from xobpm.fastapi_app import (
    ChainResolveRequest,
    MetricSynthesizeRequest,
    resolve_chain,
    synthesize_data_metrics,
)
from xobpm.guardrails import (
    ApiGuardrailConfig,
    GuardrailViolationError,
    SlidingWindowRateLimiter,
    redact_sensitive_content,
    validate_chain_complexity,
    validate_command_safety,
    validate_host,
    validate_metric_records,
    validate_payload_size,
)


class TestHostSafeguard:
    """Validates loopback-only network isolation."""

    def test_loopback_hosts_allowed(self) -> None:
        for valid in ("127.0.0.1", "localhost", "::1", "127.0.0.1:8080", "localhost:3000"):
            validate_host(valid)

    def test_external_hosts_rejected(self) -> None:
        for invalid in ("0.0.0.0", "192.168.1.50", "10.0.0.1", "api.external.com", "example.com:8080"):  # noqa: S104
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_host(invalid)
            assert exc_info.value.status_code == 403
            assert exc_info.value.guardrail == "network_isolation"


class TestPayloadSafeguard:
    """Validates body payload size limits."""

    def test_acceptable_payload_size(self) -> None:
        validate_payload_size(500)
        validate_payload_size(1024 * 500)

    def test_oversized_payload_rejected(self) -> None:
        with pytest.raises(GuardrailViolationError) as exc_info:
            validate_payload_size(2 * 1024 * 1024)
        assert exc_info.value.status_code == 413
        assert exc_info.value.guardrail == "payload_size"


class TestChainComplexitySafeguard:
    """Validates chain DSL sanitization and depth bounds."""

    def test_valid_chain_passes(self) -> None:
        validate_chain_complexity("spatial:radius=50/crossover:split_freq=120")
        validate_chain_complexity("spatial(pan=0.5) -> series_filter(cutoff_hz=1000)")

    def test_prohibited_injection_chars_rejected(self) -> None:
        for bad_dsl in (
            "spatial; rm -rf /",
            "spatial && echo hacked",
            "spatial | cat /etc/passwd",
            "spatial`id`",
            "spatial$USER",
            "spatial\x00extra",
        ):
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_chain_complexity(bad_dsl)
            assert exc_info.value.status_code == 422
            assert exc_info.value.guardrail == "input_sanitization"

    def test_excessive_step_depth_rejected(self) -> None:
        too_many_steps = "/".join([f"pedal{i}" for i in range(50)])
        with pytest.raises(GuardrailViolationError) as exc_info:
            validate_chain_complexity(too_many_steps)
        assert exc_info.value.status_code == 422
        assert exc_info.value.guardrail == "chain_complexity"

    def test_excessive_dsl_length_rejected(self) -> None:
        long_dsl = "spatial:" + "a" * 1500
        with pytest.raises(GuardrailViolationError) as exc_info:
            validate_chain_complexity(long_dsl)
        assert exc_info.value.status_code == 422
        assert exc_info.value.guardrail == "chain_complexity"


class TestMetricRecordsSafeguard:
    """Validates metric synthesis payload structure and volume boundaries."""

    def test_valid_records_pass(self) -> None:
        records = [{"frame": i, "latency_ms": 12.5 + i} for i in range(100)]
        validate_metric_records(records)

    def test_excessive_volume_rejected(self) -> None:
        cfg = ApiGuardrailConfig(max_records=10)
        oversized = [{"val": i} for i in range(20)]
        with pytest.raises(GuardrailViolationError) as exc_info:
            validate_metric_records(oversized, cfg)
        assert exc_info.value.status_code == 422
        assert exc_info.value.guardrail == "record_volume"

    def test_invalid_record_structure_rejected(self) -> None:
        invalid = ["not_a_dict", 123]  # type: ignore[list-item]
        with pytest.raises(GuardrailViolationError) as exc_info:
            validate_metric_records(invalid)
        assert exc_info.value.status_code == 422


class TestSecretRedaction:
    """Validates pattern-based credential and key scrubber."""

    def test_redact_sensitive_strings(self) -> None:
        raw_text = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9 and sk-12345678901234567890"
        redacted = redact_sensitive_content(raw_text)
        assert "Bearer [REDACTED]" in redacted
        assert "[REDACTED_SECRET_KEY]" in redacted

    def test_redact_nested_structures(self) -> None:
        data = {
            "api_key": "secret_token_12345",
            "password": "supersecretpassword",
            "meta": {
                "token": "ghp_123456789012345678901234567890123456",
                "normal": "safe_value",
            },
            "records": [
                {"auth_header": "Bearer secret_header_value_123", "count": 10}
            ],
        }
        cleaned = redact_sensitive_content(data)
        assert cleaned["api_key"] == "[REDACTED]"
        assert cleaned["password"] == "[REDACTED]"
        assert cleaned["meta"]["token"] == "[REDACTED]"
        assert cleaned["meta"]["normal"] == "safe_value"
        assert cleaned["records"][0]["auth_header"] == "[REDACTED]"
        assert cleaned["records"][0]["count"] == 10


class TestRateLimiter:
    """Validates sliding window client request rate limiter."""

    def test_rate_limiting_enforcement(self) -> None:
        limiter = SlidingWindowRateLimiter(rpm=3, window_sec=60.0)
        assert limiter.is_allowed("client-1") is True
        assert limiter.is_allowed("client-1") is True
        assert limiter.is_allowed("client-1") is True
        assert limiter.is_allowed("client-1") is False

        # Independent client key
        assert limiter.is_allowed("client-2") is True


class TestFastApiEndpointGuardrails:
    """Validates guardrails active on FastAPI endpoint handlers."""

    def test_chain_resolve_guarded_against_injection(self) -> None:
        req = ChainResolveRequest(chain_dsl="spatial; rm -rf /")
        with pytest.raises(GuardrailViolationError) as exc_info:
            resolve_chain(req)
        assert exc_info.value.status_code == 422
        assert exc_info.value.guardrail == "input_sanitization"

    def test_datagraph_synthesize_guarded_and_redacted(self) -> None:
        records = [
            {"step": 1, "api_key": "AIzaSyDummyKeyForTestingPurposes12345", "latency": 10.0}
        ]
        req = MetricSynthesizeRequest(records=records)
        res = synthesize_data_metrics(req)
        assert "total_records" in res
        assert res["total_records"] == 1


class TestCommandSafetyGuardrails:
    """Validates end-to-end command safety guardrails for .local exports, variable prefixing, wildcards, and redirection."""

    def test_local_export_references_prohibited(self) -> None:
        commands = [
            "export FOO=1 && source .env.local",
            "source .local/env",
            "export PATH=/tmp/.local/bin:$PATH",
            ". .env.local",
        ]
        for cmd in commands:
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_command_safety(cmd)
            assert exc_info.value.guardrail == "local_export_guardrail"

    def test_variable_prefixing_prohibited(self) -> None:
        commands = [
            "VAR=1 python script.py",
            "FOO=bar BAR=baz pytest",
            "XOBPM_HOST=127.0.0.1 xobpm serve",
        ]
        for cmd in commands:
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_command_safety(cmd)
            assert exc_info.value.guardrail == "variable_prefixing_guardrail"

    def test_io_redirection_prohibited(self) -> None:
        commands = [
            "echo hello > out.txt",
            "cat < input.txt",
            "python script.py >> log.txt",
            "cmd 2> err.log",
        ]
        for cmd in commands:
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_command_safety(cmd)
            assert exc_info.value.guardrail == "io_redirection_guardrail"

    def test_wildcards_prohibited(self) -> None:
        commands = [
            "ls *.py",
            "rm -f temp_?",
            "cat [a-z].txt",
        ]
        for cmd in commands:
            with pytest.raises(GuardrailViolationError) as exc_info:
                validate_command_safety(cmd)
            assert exc_info.value.guardrail == "wildcard_guardrail"
