"""Unit tests for xobpm.fastapi_app."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from xobpm.fastapi_app import (
    ChainResolveRequest,
    GovernanceCheckRequest,
    MetricSynthesizeRequest,
    VisualDatagraphRequest,
    check_governance,
    context_visualizer,
    get_rack,
    health_check,
    resolve_chain,
    synthesize_data_metrics,
    visualize_datagraph,
)


def test_health_endpoint() -> None:
    data = health_check()
    assert data["status"] in ("ok", "healthy")
    assert data["service"] == "xobpm-fastapi"


def test_rack_endpoint() -> None:
    data = get_rack()
    assert data["total"] >= 6
    pedal_names = [p["name"] for p in data["pedals"]]
    assert "spatial" in pedal_names
    assert "crossover" in pedal_names


def test_chain_resolve_endpoint() -> None:
    req = ChainResolveRequest(chain_dsl="spatial:radius=25^500@2/crossover:split_freq=120")
    data = resolve_chain(req)
    assert len(data["steps"]) == 2
    assert data["total_frames"] >= 1


def test_chain_resolve_invalid_dsl() -> None:
    req = ChainResolveRequest(chain_dsl="invalid(((")
    with pytest.raises(HTTPException) as exc_info:
        resolve_chain(req)
    assert exc_info.value.status_code == 422


def test_datagraph_synthesize_endpoint() -> None:
    records = [
        {"frame": 1, "gain": 1.2, "freq": 440},
        {"frame": 2, "gain": 1.5, "freq": 880},
    ]
    req = MetricSynthesizeRequest(records=records)
    data = synthesize_data_metrics(req)
    assert data["total_records"] == 2
    assert "gain" in data["summary_stats"]


def test_datagraph_visualize_endpoint() -> None:
    records = [
        {"idx": i, "val": i * 10, "sq": i ** 2} for i in range(10)
    ]
    req = VisualDatagraphRequest(records=records, title="API Datagraph Test")
    data = visualize_datagraph(req)
    assert data["image_format"] == "png"
    assert data["data_uri"].startswith("data:image/png;base64,")


def test_context_visualizer_endpoint() -> None:
    records = [
        {"step": i, "temperature": 30 + i * 2} for i in range(5)
    ]
    req = VisualDatagraphRequest(records=records, title="Context Temp Test")
    data = context_visualizer(req)
    assert data["records_count"] == 5
    assert "temperature" in data["summary"]


def test_governance_check_endpoint() -> None:
    req = GovernanceCheckRequest(name="inspect_status", source_id="operator://console", mutating=False)
    data = check_governance(req)
    assert data["verdict"] in ["ALLOW_SAFE", "HITL_REQUIRED", "DENY_UNSAFE"]

