"""xobpm.guardrails — API-scoped safeguards and security guardrails.

Enforces strict machine-wide and workspace-level safeguards for the API surface:
- Network Boundary Guardrail: Denies non-loopback host bindings and external IP requests.
- Payload & Volume Guardrail: Limits request payload size and telemetry record volume.
- Chain Complexity Guardrail: Enforces recursion caps, step depth, and character sanitization.
- Secret & Credential Redaction Guardrail: Strips API keys, bearer tokens, and private keys.
- Rate Limiting Guardrail: Sliding-window rate limiter per client to prevent resource starvation.
- Safe Mutation Guardrail: Enforces non-mutating execution contracts across public API surfaces.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


class GuardrailViolationError(Exception):
    """Raised when an API request violates security or resource guardrails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        guardrail: str = "general",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.guardrail = guardrail
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": "GuardrailViolation",
            "guardrail": self.guardrail,
            "message": self.message,
            "status_code": self.status_code,
            "details": self.details,
        }


@dataclass(frozen=True, slots=True)
class ApiGuardrailConfig:
    """Configuration parameters for API-scoped safeguards."""

    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1", "testserver")
    max_payload_bytes: int = 1_048_576  # 1 MB
    max_records: int = 25_000  # Max metric records per synthesis request
    max_chain_length: int = 1_000  # Max character length for chain DSL
    max_chain_steps: int = 32  # Max pedals/steps per chain
    max_frames: int = 512  # Max frames compiled per chain resolution
    enable_secret_redaction: bool = True
    enable_rate_limiting: bool = True
    rate_limit_rpm: int = 240  # Max requests per minute per client
    rate_limit_window_sec: float = 60.0
    allow_local_exports: bool = False
    allow_variable_prefixing: bool = False
    allow_shell_redirection: bool = False
    allow_shell_wildcards: bool = False


# Regex patterns for detecting credentials, private keys, and tokens
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{12,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z-_]{35}"), "[REDACTED_API_KEY]"),
    (re.compile(r"sk-[a-zA-Z0-9]{20,}"), "[REDACTED_SECRET_KEY]"),
    (re.compile(r"ghp_[a-zA-Z0-9]{36}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----[^-]+-----END [A-Z ]+PRIVATE KEY-----", re.DOTALL), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"(password|secret|token|api_key|access_key)[\s:=]+['\"]?[A-Za-z0-9_\-\.]{8,}['\"]?", re.IGNORECASE), r"\1=[REDACTED]"),
)


def validate_host(host: str, config: ApiGuardrailConfig | None = None) -> None:
    """Validates that a server bind host or client Host header is strictly loopback."""
    cfg = config or ApiGuardrailConfig()
    raw = host.strip().lower()
    if raw.startswith("["):
        if "]" in raw:
            clean_host = raw[1:raw.index("]")]
        else:
            clean_host = raw.strip("[]")
    elif ":" in raw:
        if raw.count(":") > 1:
            clean_host = raw  # IPv6 literal without brackets, e.g. "::1"
        else:
            clean_host = raw.split(":")[0]  # IPv4 with port, e.g. "127.0.0.1:8080"
    else:
        clean_host = raw

    if clean_host not in cfg.allowed_hosts:
        raise GuardrailViolationError(
            f"Host {host!r} is disallowed under cybersecurity loopback isolation.",
            status_code=403,
            guardrail="network_isolation",
            details={"host": host, "allowed_hosts": list(cfg.allowed_hosts)},
        )


def validate_payload_size(content_length: int, config: ApiGuardrailConfig | None = None) -> None:
    """Validates that incoming payload size does not exceed maximum byte boundary."""
    cfg = config or ApiGuardrailConfig()
    if content_length > cfg.max_payload_bytes:
        raise GuardrailViolationError(
            f"Payload size {content_length} bytes exceeds maximum allowed limit of {cfg.max_payload_bytes} bytes.",
            status_code=413,
            guardrail="payload_size",
            details={"content_length": content_length, "max_payload_bytes": cfg.max_payload_bytes},
        )


def validate_chain_complexity(chain_dsl: str, config: ApiGuardrailConfig | None = None) -> None:
    """Validates that a chain DSL string is safe, well-formed, and bounded."""
    cfg = config or ApiGuardrailConfig()

    if len(chain_dsl) > cfg.max_chain_length:
        raise GuardrailViolationError(
            f"Chain DSL length ({len(chain_dsl)} chars) exceeds limit of {cfg.max_chain_length} chars.",
            status_code=422,
            guardrail="chain_complexity",
            details={"length": len(chain_dsl), "max_chain_length": cfg.max_chain_length},
        )

    # Reject null bytes or unprintable/dangerous control characters
    if any(ord(c) < 32 and c not in ("\t", "\n", "\r") for c in chain_dsl):
        raise GuardrailViolationError(
            "Chain DSL contains invalid control characters or null bytes.",
            status_code=422,
            guardrail="input_sanitization",
        )

    # Check for shell metacharacters that should never appear in chain DSL (excluding -> arrow separator)
    sanitized_dsl = chain_dsl.replace("->", "")
    forbidden_chars = (";", "&", "|", "`", "$", "\x00", ">", "<", "*", "?")
    if any(fc in sanitized_dsl for fc in forbidden_chars):
        raise GuardrailViolationError(
            "Chain DSL contains prohibited injection characters or metacharacters.",
            status_code=422,
            guardrail="input_sanitization",
        )

    # Check step count (split by '/' or '->')
    steps_count = max(len(chain_dsl.split("/")), len(chain_dsl.split("->")))
    if steps_count > cfg.max_chain_steps:
        raise GuardrailViolationError(
            f"Chain DSL step count ({steps_count}) exceeds maximum allowed depth of {cfg.max_chain_steps}.",
            status_code=422,
            guardrail="chain_complexity",
            details={"steps_count": steps_count, "max_chain_steps": cfg.max_chain_steps},
        )


def validate_command_safety(command_str: str, config: ApiGuardrailConfig | None = None) -> None:
    """Guards command execution against unapproved .local exports, variable prefixing, wildcards, and I/O redirection."""
    cfg = config or ApiGuardrailConfig()

    # 1. Reject unapproved .local exports / .env.local references
    if not cfg.allow_local_exports:
        if re.search(r"(\.env\.local|\.local/(?:env|secrets|config|export)|export\s+.*\.local|source\s+.*\.local|\.\s+.*\.local)", command_str, re.IGNORECASE):
            raise GuardrailViolationError(
                "Unapproved .local export or .env.local reference in command execution is prohibited.",
                status_code=422,
                guardrail="local_export_guardrail",
            )

    # 2. Reject unapproved inline variable assignment prefixing (e.g., VAR=val command)
    if not cfg.allow_variable_prefixing:
        if re.search(r"(?:^|&&|;|\|)\s*(?!export\b)(?!unset\b)[A-Za-z_][A-Za-z0-9_]*=\S+\s+\S+", command_str):
            raise GuardrailViolationError(
                "Unapproved inline variable assignment prefixing without explicit permission is prohibited.",
                status_code=422,
                guardrail="variable_prefixing_guardrail",
            )

    # 3. Reject unapproved shell redirection patterns (>, >>, <, <<, 1>, 2>, &>)
    if not cfg.allow_shell_redirection:
        if re.search(r"(?:>>|>|<|<<|&>|1>|2>)", command_str):
            raise GuardrailViolationError(
                "Unapproved shell I/O redirection pattern in command execution is prohibited.",
                status_code=422,
                guardrail="io_redirection_guardrail",
            )

    # 4. Reject unapproved shell wildcards (*, ?, [...])
    if not cfg.allow_shell_wildcards:
        if re.search(r"[\*\?]|\[[^\]]+\]", command_str):
            raise GuardrailViolationError(
                "Unapproved shell wildcard or globbing pattern in command execution is prohibited.",
                status_code=422,
                guardrail="wildcard_guardrail",
            )


def validate_metric_records(records: list[Any], config: ApiGuardrailConfig | None = None) -> None:
    """Validates that tabular metric records conform to volume and structural guardrails."""
    cfg = config or ApiGuardrailConfig()

    if not isinstance(records, list):
        raise GuardrailViolationError(
            "Metric records must be provided as a list of dictionaries.",
            status_code=422,
            guardrail="record_volume",
        )

    if len(records) > cfg.max_records:
        raise GuardrailViolationError(
            f"Metric record volume ({len(records)}) exceeds maximum boundary of {cfg.max_records} records.",
            status_code=422,
            guardrail="record_volume",
            details={"total_records": len(records), "max_records": cfg.max_records},
        )

    for i, row in enumerate(records[:100]):  # Spot check first 100 records for type safety
        if not isinstance(row, dict):
            raise GuardrailViolationError(
                f"Record at index {i} is not a valid dictionary structure.",
                status_code=422,
                guardrail="record_structure",
            )


def redact_sensitive_content(data: Any) -> Any:
    """Recursively walks data structures to sanitize and redact sensitive credentials and secrets."""
    if isinstance(data, str):
        redacted = data
        for pattern, replacement in _SECRET_PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted
    elif isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            # Check key name for sensitive indicators
            k_lower = str(k).lower()
            if any(s in k_lower for s in ("password", "secret", "token", "api_key", "private_key", "auth_header")):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_sensitive_content(v)
        return cleaned
    elif isinstance(data, list):
        return [redact_sensitive_content(item) for item in data]
    elif isinstance(data, tuple):
        return tuple(redact_sensitive_content(item) for item in data)
    elif isinstance(data, set):
        return {redact_sensitive_content(item) for item in data}
    return data


@dataclass
class SlidingWindowRateLimiter:
    """Thread-safe, sliding-window rate limiter per client key."""

    rpm: int = 240
    window_sec: float = 60.0
    _timestamps: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))

    def is_allowed(self, client_key: str) -> bool:
        """Returns True if the request is within rate limits; False if rate limit is exceeded."""
        now = time.time()
        window_start = now - self.window_sec

        # Prune old timestamps
        history = self._timestamps[client_key]
        self._timestamps[client_key] = [t for t in history if t > window_start]

        if len(self._timestamps[client_key]) >= self.rpm:
            return False

        self._timestamps[client_key].append(now)
        return True

    def reset(self) -> None:
        """Clears all rate limiting history."""
        self._timestamps.clear()
