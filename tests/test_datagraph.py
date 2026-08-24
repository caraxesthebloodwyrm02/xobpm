"""Unit tests for xobpm.datagraph data synthesis and visual context visualizer."""

from __future__ import annotations

import numpy as np
import pytest

from xobpm.datagraph import (
    render_visual_datagraph,
    synthesize_metrics,
    transform_context_visualizer,
)


def test_synthesize_metrics_empty() -> None:
    synthesized = synthesize_metrics([])
    assert synthesized.total_records == 0
    assert synthesized.dimensions == []
    assert synthesized.health_index == 1.0


def test_synthesize_metrics_flat_integers_and_floats() -> None:
    records = [
        {"step": 1, "cpu_pct": 20, "latency_ms": 12.5, "status": "ok"},
        {"step": 2, "cpu_pct": 35, "latency_ms": 14.1, "status": "ok"},
        {"step": 3, "cpu_pct": 80, "latency_ms": 45.2, "status": "warn"},
        {"step": 4, "cpu_pct": 45, "latency_ms": 18.0, "status": "ok"},
    ]

    synthesized = synthesize_metrics(records, index_col="step")
    assert synthesized.total_records == 4
    assert set(synthesized.dimensions) == {"cpu_pct", "latency_ms"}
    assert "cpu_pct" in synthesized.summary_stats
    assert synthesized.summary_stats["cpu_pct"]["mean"] == pytest.approx(45.0)
    assert "cpu_pct" in synthesized.correlation_matrix
    assert 0.0 <= synthesized.health_index <= 1.0


def test_render_visual_datagraph_renders_valid_base64() -> None:
    # Synthesize synthetic wave data
    t = np.linspace(0, 10, 50)
    records = [
        {"step": int(i), "signal": float(np.sin(ti)), "damping": float(np.exp(-0.1 * ti))}
        for i, ti in enumerate(t)
    ]

    synthesized = synthesize_metrics(records, index_col="step")
    datagraph = render_visual_datagraph(synthesized, title="Test Waveform Datagraph")

    assert datagraph.image_format == "png"
    assert len(datagraph.image_base64) > 100
    assert datagraph.to_data_uri().startswith("data:image/png;base64,")
    assert "trajectory_curves" in datagraph.structural_components
    assert "variance_field" in datagraph.structural_components
    assert "correlation_heatmap" in datagraph.structural_components


def test_transform_context_visualizer() -> None:
    metrics = [
        {"frame": 0, "energy": 100, "spatial_x": 0.1},
        {"frame": 1, "energy": 120, "spatial_x": 0.3},
        {"frame": 2, "energy": 80, "spatial_x": -0.2},
    ]

    result = transform_context_visualizer(metrics, context_label="Test Context")
    assert result["context_label"] == "Test Context"
    assert result["records_count"] == 3
    assert result["data_uri"].startswith("data:image/png;base64,")
    assert "energy" in result["summary"]
