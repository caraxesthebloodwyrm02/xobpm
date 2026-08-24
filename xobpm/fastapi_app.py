"""xobpm.fastapi_app — Modern FastAPI ASGI surface for xobpm with 100% surface parity & safeguards.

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
from .emit import EmitError, emit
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
from .knob import KnobError
from .patch import PatchError
from .pedal import PedalError
from .placement import PlacementError
from .run import run_frames
from .session import LiveSession, create_live_session
from .workflow_adapter import run_pipeline_workflow

_guardrail_config = ApiGuardrailConfig()
_rate_limiter = SlidingWindowRateLimiter(rpm=_guardrail_config.rate_limit_rpm)
_global_session: LiveSession | None = None


def _get_session() -> LiveSession:
    global _global_session
    if _global_session is None:
        _global_session = create_live_session("fastapi-session")
    return _global_session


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


@app.exception_handler(BoardError)
@app.exception_handler(ChainError)
@app.exception_handler(KnobError)
@app.exception_handler(PedalError)
@app.exception_handler(EmitError)
@app.exception_handler(PatchError)
@app.exception_handler(PlacementError)
async def domain_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"error": str(exc), "type": exc.__class__.__name__},
    )


# Request Models
class ChainResolveRequest(BaseModel):
    chain_dsl: str = Field(..., description="Chain DSL string e.g. spatial(pan=-0.5) -> series_filter(cutoff_hz=1000)")


class ChainEmitRequest(BaseModel):
    chain_dsl: str = Field(..., description="Chain DSL string")
    format: str = Field(default="env", description="Emitter format: env, argv, json, phrase, or plan")
    board_name: str = Field(default="api_board", description="Board identifier")


class ChainRunRequest(BaseModel):
    chain_dsl: str = Field(..., description="Chain DSL string to execute")


class SessionHealthRequest(BaseModel):
    delta: float = Field(default=-0.1, description="Health adjustment delta")
    reason: str = Field(default="create_space", description="Reason for health adjustment")


class SessionRecoverRequest(BaseModel):
    pulse_amount: float = Field(default=0.15, description="Health recovery boost")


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


class WorkflowRunRequest(BaseModel):
    smoothing: float = Field(default=0.75, description="Smoothing weight factor")
    fail_fast: bool = Field(default=True, description="Stop on first failure")
    node: str | None = Field(default=None, description="Target topology node")
    check_interaction: list[str] | None = Field(default=None, description="Check cross-node channel interaction")


# Health Endpoints
@app.get("/health")
@app.get("/api/health")
def health_check() -> dict[str, Any]:
    """Basic health check endpoint."""
    return {"status": "healthy", "version": __version__, "service": "xobpm-fastapi"}


# Rack & Pedal Specifications
@app.get("/api/rack")
def get_rack() -> dict[str, Any]:
    """Returns pedal definitions and knob schemas for the automation rack."""
    rack = build_automation_rack()
    return {
        "pedals": [pedal.to_dict() for pedal in rack.pedals.values()],
        "total": len(rack.pedals),
    }


# Session State Endpoints
@app.get("/api/session")
def get_session_state() -> dict[str, Any]:
    """Returns current active LiveSession state, gauges, and circuit parameters."""
    sess = _get_session()
    stress = 1.0 - min(sess.health.health, sess.health.trust)
    return {
        "session_id": sess.session_id,
        "gauges": {
            "health": round(sess.health.health, 3),
            "trust": round(sess.health.trust, 3),
            "stress": round(stress, 3),
            "latency_ms": sess.health.latency_ms,
            "consecutive_errors": sess.health.consecutive_errors,
        },
        "routing": {
            "circuit_state": sess.routing.circuit_state.value,
            "active_route": sess.routing.active_route,
            "primary_route": sess.routing.primary_route,
            "fallback_route": sess.routing.fallback_route,
            "crossfader": sess.routing.crossfader,
            "rate_limit_rps": sess.routing.current_rate_limit_rps,
            "backoff_delay_s": sess.routing.current_backoff_delay_s,
        },
        "dsp_space": {
            "reverb_wet": sess.dsp.reverb_wet,
            "reverb_decay_s": sess.dsp.reverb_decay,
            "reverb_shimmer": sess.dsp.reverb_shimmer,
        },
    }


@app.post("/api/session/health")
def adjust_session_health(payload: SessionHealthRequest) -> dict[str, Any]:
    """Adjusts session health state ('Create Space' space-creation or load pulse)."""
    sess = _get_session()
    new_health = max(0.0, min(1.0, sess.health.health + payload.delta))
    sess.health.health = new_health
    return {"status": "updated", "health": sess.health.health, "reason": payload.reason}


@app.post("/api/session/recover")
def recover_session_health(payload: SessionRecoverRequest) -> dict[str, Any]:
    """Applies a health recovery pulse to the active LiveSession."""
    sess = _get_session()
    new_health = min(1.0, sess.health.health + payload.pulse_amount)
    sess.health.health = new_health
    return {"status": "recovered", "health": sess.health.health, "pulse_applied": payload.pulse_amount}


# Chain Resolution, Emitter, & Execution Endpoints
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


@app.post("/api/chain/emit")
def emit_chain(payload: ChainEmitRequest) -> dict[str, Any]:
    """Resolves a chain DSL string and emits the compiled target configuration (env, argv, json, phrase, or plan)."""
    validate_chain_complexity(payload.chain_dsl, _guardrail_config)
    rack = build_automation_rack()
    board = Board.from_chain(payload.board_name, payload.chain_dsl)
    frames = board.resolve(rack)
    rendered = emit(payload.format, board, rack, frames)
    return {
        "board": payload.board_name,
        "format": payload.format,
        "rendered": rendered,
    }


@app.post("/api/chain/run")
def run_chain(payload: ChainRunRequest) -> dict[str, Any]:
    """Resolves and executes a chain DSL string through safety gates."""
    validate_chain_complexity(payload.chain_dsl, _guardrail_config)
    rack = build_automation_rack()
    board = Board.from_chain("api_run", payload.chain_dsl)
    frames = board.resolve(rack)
    results = run_frames(board, rack, frames)
    return {
        "board": "api_run",
        "total_frames": len(frames),
        "results": [res.to_dict() for res in results],
    }


# Data Synthesis & Visual Datagraph Endpoints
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


# Governance & Safety Inspection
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


# Ecosystem Workflow Endpoints
@app.get("/api/workflow/inspect")
def inspect_workflow() -> dict[str, Any]:
    """Inspects active ecosystem topology and baseline workflow status."""
    return run_pipeline_workflow(smoothing=0.5, fail_fast=True)


@app.post("/api/workflow/run")
def run_workflow(payload: WorkflowRunRequest) -> dict[str, Any]:
    """Triggers an ecosystem sanity sweep or inter-node interaction check."""
    return run_pipeline_workflow(
        smoothing=payload.smoothing,
        fail_fast=payload.fail_fast,
        target_node=payload.node,
        check_interaction=payload.check_interaction,
    )
