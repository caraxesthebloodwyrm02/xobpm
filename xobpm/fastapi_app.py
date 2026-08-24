"""xobpm.fastapi_app — Modern FastAPI ASGI surface for xobpm.

Exposes REST and visual context synthesis endpoints using FastAPI, pydantic,
pandas, and matplotlib datagraph rendering.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ._version import __version__
from .automation import build_automation_rack
from .board import Board, BoardError
from .chain import ChainError
from .datagraph import render_visual_datagraph, synthesize_metrics, transform_context_visualizer
from .governance import PatternClassifier

app = FastAPI(
    title="xobpm API Surface",
    description="Studio pedalboard control, automated data synthesis, and visual context visualizer",
    version=__version__,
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
    """Resolves and expands a chain DSL string into structured execution frames."""
    rack = build_automation_rack()
    try:
        board = Board.from_chain("api_chain", payload.chain_dsl)
        frames = board.resolve(rack)
    except (BoardError, ChainError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "steps": [step.to_dict() for step in board.steps],
        "frames": [frame.to_dict() for frame in frames],
        "total_frames": len(frames),
    }


@app.post("/api/datagraph/synthesize")
def synthesize_data_metrics(payload: MetricSynthesizeRequest) -> dict[str, Any]:
    """Synthesizes flat metrics and integers into tabular frames and derived statistics."""
    synthesized = synthesize_metrics(
        payload.records,
        metric_keys=payload.metric_keys,
        index_col=payload.index_col,
    )
    return {
        "total_records": synthesized.total_records,
        "dimensions": synthesized.dimensions,
        "health_index": synthesized.health_index,
        "summary_stats": synthesized.summary_stats,
        "correlation_matrix": synthesized.correlation_matrix,
    }


@app.post("/api/datagraph/visualize")
def visualize_datagraph(payload: VisualDatagraphRequest) -> dict[str, Any]:
    """Transforms flat metrics and integers into visual datagraph structures."""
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
    return transform_context_visualizer(payload.records, context_label=payload.title)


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
