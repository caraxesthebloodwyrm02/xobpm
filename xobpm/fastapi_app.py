"""xobpm.fastapi_app — Modern FastAPI ASGI surface for xobpm with integrated API-scoped safeguards.

Exposes REST and visual context synthesis endpoints using FastAPI, pydantic,
pandas, and matplotlib datagraph rendering, guarded by strict cybersecurity and resource boundaries.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from ._version import __version__
from .automation import build_automation_rack
from .board import Board, BoardError
from .chain import ChainError
from .datagraph import render_visual_datagraph, synthesize_metrics, transform_context_visualizer
from .governance import PatternClassifier
from .guardrails import (
    ApiGuardrailConfig,
    GuardrailViolationError,
    SlidingWindowRateLimiter,
    redact_sensitive_content,
    validate_chain_complexity,
    validate_host,
    validate_metric_records,
    validate_payload_size,
)

_guardrail_config = ApiGuardrailConfig()
_rate_limiter = SlidingWindowRateLimiter(rpm=_guardrail_config.rate_limit_rpm)


class SafeguardMiddleware(BaseHTTPMiddleware):
    """Intercepts requests to enforce loopback host isolation, payload limits, rate limits, and response redaction."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # 1. Host isolation guardrail
        host_header = request.headers.get("host", "127.0.0.1")
        try:
            validate_host(host_header, _guardrail_config)
        except GuardrailViolationError as err:
            return JSONResponse(status_code=err.status_code, content=err.to_dict())

        # 2. Payload size guardrail
        content_length_hdr = request.headers.get("content-length")
        if content_length_hdr:
            try:
                content_len = int(content_length_hdr)
                validate_payload_size(content_len, _guardrail_config)
            except (ValueError, GuardrailViolationError) as err:
                if isinstance(err, GuardrailViolationError):
                    return JSONResponse(status_code=err.status_code, content=err.to_dict())

        # 3. Rate limiting guardrail
        if _guardrail_config.enable_rate_limiting:
            client_ip = request.client.host if request.client else "127.0.0.1"
            if not _rate_limiter.is_allowed(client_ip):
                rate_err = GuardrailViolationError(
                    "Rate limit exceeded. Please throttle API requests.",
                    status_code=429,
                    guardrail="rate_limiting",
                    details={"client_ip": client_ip, "rpm_limit": _guardrail_config.rate_limit_rpm},
                )
                return JSONResponse(status_code=429, content=rate_err.to_dict())

        # 4. Dispatch request
        response = await call_next(request)
        return response


app = FastAPI(
    title="xobpm API Surface",
    description="Studio pedalboard control, automated data synthesis, and visual context visualizer with API-scoped safeguards",
    version=__version__,
)

app.add_middleware(SafeguardMiddleware)


@app.exception_handler(GuardrailViolationError)
async def guardrail_violation_handler(_request: Request, exc: GuardrailViolationError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_dict(),
    )


class ChainResolveRequest(BaseModel):
    chain_dsl: str = Field(..., description="Chain DSL string e.g. spatial(pan=-0.5) -> series_filter(cutoff_hz=1000)")


class MetricSynthesizeRequest(BaseModel):
    records: list[dict[str, Any]] = Field(..., description="Flat metric records or telemetry series")
    metric_keys: list[str] | None = Field(default=None, description="Subset of keys to synthesize")
    index_col: str | None = Field(default=None, description="Index column name")


class VisualDatagraphRequest(BaseModel):
    records: list[dict[str, Any]] = Field(..., description="Flat metric records or integer arrays")
    title: str = Field(default="xobpm Context Visualizer", description="Datagraph visual title")
    style_dark: bool = Field(default=True, description="Render in dark theme")


class GovernanceCheckRequest(BaseModel):
    name: str = Field(..., description="Action name or raw intent")
    source_id: str = Field(default="operator://console", description="Source identifier")
    mutating: bool = Field(default=False, description="Whether action mutates state")


@app.get("/health")
def health_check() -> dict[str, Any]:
    """Basic health check endpoint."""
    return {"status": "ok", "version": __version__, "service": "xobpm-fastapi"}


@app.get("/api/rack")
def get_rack() -> dict[str, Any]:
    """Returns pedal definitions and knob schemas for the automation rack."""
    rack = build_automation_rack()
    return {
        "pedals": [pedal.to_dict() for pedal in rack.pedals.values()],
        "total": len(rack.pedals),
    }


@app.post("/api/chain/resolve")
def resolve_chain(payload: ChainResolveRequest) -> dict[str, Any]:
    """Resolves and expands a chain DSL string into structured execution frames guarded by complexity bounds."""
    validate_chain_complexity(payload.chain_dsl, _guardrail_config)
    rack = build_automation_rack()
    try:
        board = Board.from_chain("api_chain", payload.chain_dsl)
        frames = board.resolve(rack)
    except (BoardError, ChainError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if len(frames) > _guardrail_config.max_frames:
        raise GuardrailViolationError(
            f"Expanded frame count ({len(frames)}) exceeds safety limit {_guardrail_config.max_frames}.",
            status_code=422,
            guardrail="frame_expansion_cap",
        )

    return {
        "steps": [step.to_dict() for step in board.steps],
        "frames": [frame.to_dict() for frame in frames],
        "total_frames": len(frames),
    }


@app.post("/api/datagraph/synthesize")
def synthesize_data_metrics(payload: MetricSynthesizeRequest) -> dict[str, Any]:
    """Synthesizes flat metrics and integers into tabular frames and derived statistics."""
    validate_metric_records(payload.records, _guardrail_config)
    synthesized = synthesize_metrics(
        payload.records,
        metric_keys=payload.metric_keys,
        index_col=payload.index_col,
    )
    result = {
        "total_records": synthesized.total_records,
        "dimensions": synthesized.dimensions,
        "health_index": synthesized.health_index,
        "summary_stats": synthesized.summary_stats,
        "correlation_matrix": synthesized.correlation_matrix,
    }
    return redact_sensitive_content(result) if _guardrail_config.enable_secret_redaction else result


@app.post("/api/datagraph/visualize")
def visualize_datagraph(payload: VisualDatagraphRequest) -> dict[str, Any]:
    """Transforms flat metrics and integers into visual datagraph structures."""
    validate_metric_records(payload.records, _guardrail_config)
    synthesized = synthesize_metrics(payload.records)
    datagraph = render_visual_datagraph(
        synthesized,
        title=payload.title,
        style_dark=payload.style_dark,
    )
    return {
        "data_uri": datagraph.to_data_uri(),
        "image_format": datagraph.image_format,
        "metadata": datagraph.metadata,
        "structural_components": datagraph.structural_components,
    }


@app.post("/api/context/visualizer")
def context_visualizer(payload: VisualDatagraphRequest) -> dict[str, Any]:
    """Tailored context visualizer combining data synthesis and structural rendering."""
    validate_metric_records(payload.records, _guardrail_config)
    raw = transform_context_visualizer(payload.records, context_label=payload.title)
    return redact_sensitive_content(raw) if _guardrail_config.enable_secret_redaction else raw


@app.post("/api/governance/check")
def check_governance(payload: GovernanceCheckRequest) -> dict[str, Any]:
    """Evaluates an action against safety and governance classification rules."""
    classifier = PatternClassifier()
    result = classifier.classify(
        raw_intent=payload.name,
        parameters={},
        source_id=payload.source_id,
        mutating=payload.mutating,
    )
    return result.to_dict()
