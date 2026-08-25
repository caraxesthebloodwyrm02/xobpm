"""Constraint and compliance verification harness.

Implements structural comparison, resource boundary validation, and safety parity checking
between the custom standard-library API server and the FastAPI ASGI service.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .api import HttpRequest, XobpmApiServer
from .fastapi_app import (
    ChainResolveRequest,
    GovernanceCheckRequest,
    VisualDatagraphRequest,
    check_governance,
    context_visualizer,
    resolve_chain,
)


@dataclass(slots=True)
class ParityResult:
    """Carries the outcome of a framework compliance or behavior parity check."""

    is_equivalent: bool
    stdlib_rejected: bool
    fastapi_rejected: bool
    stdlib_status_code: int
    fastapi_status_code: int
    stdlib_frames_count: int | None = None
    fastapi_frames_count: int | None = None
    stdlib_verdict: str | None = None
    fastapi_verdict: str | None = None


@dataclass(slots=True)
class DataSynthesisResult:
    """Outcome of data synthesis and visualization checks."""

    health_index: float
    dimensions: list[str]
    records_count: int
    has_valid_plots: bool
    summary: dict[str, Any]


class ConstraintHarness:
    """Layered constraint verification harness for TDD and architecture mapping."""

    def __init__(self, max_frames_limit: int = 256, default_timeout_ms: float = 100.0):
        self.max_frames_limit = max_frames_limit
        self.default_timeout_ms = default_timeout_ms
        self.api_server = XobpmApiServer()

    def verify_chain_resolution(self, chain_dsl: str) -> ParityResult:
        """Runs the chain DSL through both servers to assert routing and parser parity."""
        # 1. Stdlib Request execution
        stdlib_body = json.dumps({"chain": chain_dsl, "max_frames": self.max_frames_limit}).encode("utf-8")
        stdlib_req = HttpRequest(
            method="POST",
            path="/api/chain/resolve",
            query={},
            headers={"content-type": "application/json"},
            body=stdlib_body,
        )

        # We run the coroutine synchronously for TDD inspection
        import asyncio
        stdlib_resp = asyncio.run(self.api_server.handle_resolve_chain(stdlib_req))
        stdlib_data = json.loads(stdlib_resp.body.decode("utf-8"))

        # 2. FastAPI Request execution
        fastapi_req = ChainResolveRequest(chain_dsl=chain_dsl)

        fastapi_rejected = False
        fastapi_status_code = 200
        fastapi_frames_count = None

        from fastapi import HTTPException
        try:
            fastapi_data = resolve_chain(fastapi_req)
            fastapi_frames_count = fastapi_data.get("total_frames")
        except HTTPException as exc:
            fastapi_rejected = True
            fastapi_status_code = exc.status_code
        except Exception:
            fastapi_rejected = True
            fastapi_status_code = 500

        stdlib_rejected = stdlib_resp.status != 200
        stdlib_frames_count = stdlib_data.get("frame_count") if not stdlib_rejected else None

        is_equivalent = (stdlib_rejected == fastapi_rejected) and (stdlib_frames_count == fastapi_frames_count)

        return ParityResult(
            is_equivalent=is_equivalent,
            stdlib_rejected=stdlib_rejected,
            fastapi_rejected=fastapi_rejected,
            stdlib_status_code=stdlib_resp.status,
            fastapi_status_code=fastapi_status_code,
            stdlib_frames_count=stdlib_frames_count,
            fastapi_frames_count=fastapi_frames_count,
        )

    def verify_governance_check(self, name: str, mutating: bool = False) -> ParityResult:
        """Asserts policy verdict and safety classification parity."""
        # 1. Stdlib Governance Check
        stdlib_body = json.dumps({
            "intent": name,
            "parameters": {},
            "source_id": "operator://console",
            "depth": 1,
            "mutating": mutating,
        }).encode("utf-8")
        stdlib_req = HttpRequest(
            method="POST",
            path="/api/governance/classify",
            query={},
            headers={"content-type": "application/json"},
            body=stdlib_body,
        )

        import asyncio
        stdlib_resp = asyncio.run(self.api_server.handle_governance_classify(stdlib_req))
        stdlib_data = json.loads(stdlib_resp.body.decode("utf-8"))

        # Extract verdict - stdlib returns full MCP JSON-RPC envelope or response
        # We need to grab the verdict cleanly.
        stdlib_verdict = None
        if "content" in stdlib_data:
            # MCP Tool Response format
            for item in stdlib_data.get("content", []):
                if item.get("type") == "text":
                    try:
                        inner = json.loads(item["text"])
                        stdlib_verdict = inner.get("verdict")
                    except Exception:  # noqa: S110
                        pass
        elif "result" in stdlib_data:
            stdlib_verdict = stdlib_data["result"].get("verdict")
        else:
            stdlib_verdict = stdlib_data.get("verdict")

        # 2. FastAPI Governance Check
        fastapi_req = GovernanceCheckRequest(name=name, source_id="operator://console", mutating=mutating)
        fastapi_data = check_governance(fastapi_req)
        fastapi_verdict = fastapi_data.get("verdict")

        is_equivalent = (stdlib_verdict == fastapi_verdict)

        return ParityResult(
            is_equivalent=is_equivalent,
            stdlib_rejected=False,
            fastapi_rejected=False,
            stdlib_status_code=stdlib_resp.status,
            fastapi_status_code=200,
            stdlib_verdict=stdlib_verdict,
            fastapi_verdict=fastapi_verdict,
        )

    def verify_data_synthesis(self, records: list[dict[str, Any]]) -> DataSynthesisResult:
        """Validates that telemetry data is correctly synthesized, analyzed, and mapped to visualization."""
        req = VisualDatagraphRequest(records=records, title="Harness Temp Test")
        data = context_visualizer(req)

        has_valid_plots = "data_uri" in data and data["data_uri"].startswith("data:image/png;base64,")

        return DataSynthesisResult(
            health_index=data.get("health_index", 1.0),
            dimensions=data.get("dimensions", []),
            records_count=data.get("records_count", 0),
            has_valid_plots=has_valid_plots,
            summary=data.get("summary", {}),
        )
