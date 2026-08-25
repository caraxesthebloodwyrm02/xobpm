"""Unit tests for scripts/unified_pipeline.py."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.unified_pipeline import check_target_stability, check_topology_channel, run_pipeline
from xobpm._workflow_target import scale


def test_target_stability_pass() -> None:
    target = check_target_stability(scale)
    assert target == "xobpm._workflow_target:scale"


def test_topology_channel_evaluation() -> None:
    status = check_topology_channel("xobpm", "xobpm", "xobpm:subprocess")
    assert status in ("approved", "operator_bound")


def test_unified_pipeline_run_single_axis(tmp_path: Path) -> None:
    receipts_file = tmp_path / "pipeline-receipts.jsonl"
    summary = run_pipeline(
        axis_name="linear",
        receipts_path=receipts_file,
        quiet=True,
        emit_json=False,
    )
    assert summary["pipeline"] == "unified"
    assert summary["total_iterations"] == 5
    assert summary["axes_run"] == ["linear"]
    assert receipts_file.exists()

    lines = receipts_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 5
    first_receipt = json.loads(lines[0])
    assert first_receipt["axis"] == "linear"
    assert first_receipt["frame_index"] == 0
    assert first_receipt["frame_value"] == 0.0


def test_unified_pipeline_run_all_axes(tmp_path: Path) -> None:
    receipts_file = tmp_path / "pipeline-receipts.jsonl"
    summary = run_pipeline(
        axis_name="all",
        receipts_path=receipts_file,
        quiet=True,
        emit_json=False,
    )
    assert summary["total_iterations"] == 22
    assert summary["axes_run"] == ["linear", "exp", "set", "wave"]
    assert receipts_file.exists()

    lines = receipts_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 22
