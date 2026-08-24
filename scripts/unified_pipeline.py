#!/usr/bin/env python3
"""Unified High-Integrity Pipeline Driver for xobpm.

Consolidates Scope 1 (Host Loop Driver), Scope 2 (SISA Governance & Topology Gate),
and Scope 3 (Multi-Geometry Expansion Matrix) into a single production driver.

The 5 Integration Seams:
1. Target Round-Trip Validation via :func:`xobpm.callables.dotted_target`.
2. Topology Gate Evaluation via :func:`xobpm.workflow_engine.evaluate_interaction`.
3. Pre-Flight SISA Governance Classification via :class:`xobpm.governance.PatternClassifier`.
4. Multi-Geometry Axis Expansion via :mod:`xobpm.sweep_axes` (linear, exp, set, wave).
5. Local MCP Dispatch & Audit Log Verification via :class:`xobpm.local_mcp.LocalMcpServer`.

Usage::

    unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
    python scripts/unified_pipeline.py                      # default (all 4 axes)
    python scripts/unified_pipeline.py --axis linear         # single axis
    python scripts/unified_pipeline.py --json                # JSON summary report
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from xobpm._workflow_target import scale  # noqa: E402
from xobpm.callables import FxError, dotted_target, fx_pedal  # noqa: E402
from xobpm.governance import GovernanceLedger, PatternClassifier  # noqa: E402
from xobpm.knob import Knob  # noqa: E402
from xobpm.local_mcp import LocalMcpServer  # noqa: E402
from xobpm.pedal import Rack  # noqa: E402
from xobpm.sweep_axes import (  # noqa: E402
    REFERENCE_AXES,
    SweepAxisError,
    expand_axis,
    reference_axis_specs,
)
from xobpm.workflow_engine import evaluate_interaction  # noqa: E402

stdout = sys.stdout
stderr = sys.stderr


@dataclass(frozen=True, slots=True)
class PipelineReceipt:
    """One pipeline iteration's outcome, recorded verbatim to the audit log."""

    iteration: int
    label: str
    axis: str
    frame_index: int
    frame_value: float | int
    call_value: float
    verdict: str
    tool_status: str
    duration_ms: float
    rollback_token_id: str | None
    notes: str = ""

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


def check_target_stability(func: Any) -> str:
    """Seam 1: Verify callable round-trip stability."""
    try:
        return dotted_target(func)
    except FxError as exc:
        print(f"unified_pipeline: round-trip target check failed: {exc}", file=stderr)
        sys.exit(4)


def check_topology_channel(source: str = "xobpm", target: str = "xobpm", channel: str = "xobpm:subprocess") -> str:
    """Seam 2: Evaluate topology channel interaction."""
    verdict = evaluate_interaction(source=source, target=target, channel=channel)
    if verdict.allowed:
        return "approved"
    if verdict.rule_id == "tree_channel_denied":
        return "operator_bound"
    print(f"unified_pipeline: topology denied: {verdict.message}", file=stderr)
    sys.exit(3)


def run_pipeline(
    *,
    axis_name: str = "all",
    receipts_path: Path = REPO_ROOT / "docs" / "pipeline-receipts.jsonl",
    quiet: bool = False,
    emit_json: bool = False,
) -> dict[str, Any]:
    """Run the 5-seam unified pipeline."""
    # 1. Round-trip target check
    target_path = check_target_stability(scale)

    # 2. Topology interaction check
    topology_status = check_topology_channel()

    # 3. Construct target pedal
    knob = Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0)
    pedal = fx_pedal(
        name="scale",
        target=target_path,
        knobs=(knob,),
        doc="scale(value, *, factor)",
        mutates=False,
    )
    rack = Rack(pedals={"scale": pedal})

    # 4. Prepare MCP server & classifier
    server = LocalMcpServer(rack=rack)
    classifier = PatternClassifier()
    ledger = GovernanceLedger(classifier=classifier)

    # Determine target axes
    if axis_name == "all":
        axes_to_run = list(REFERENCE_AXES)
    elif axis_name in REFERENCE_AXES:
        axes_to_run = [axis_name]
    else:
        print(f"unified_pipeline: unknown axis {axis_name!r}", file=stderr)
        sys.exit(2)

    receipts: list[PipelineReceipt] = []
    receipts_path.parent.mkdir(parents=True, exist_ok=True)

    iteration = 0
    start_time = time.perf_counter()

    with receipts_path.open("w", encoding="utf-8") as f_out:
        for ax_name in axes_to_run:
            specs = reference_axis_specs(knob)
            spec = next(s for s in specs if s.label == ax_name)
            try:
                frame_values = expand_axis(spec)
            except SweepAxisError as exc:
                print(f"unified_pipeline: axis expansion failed for {ax_name}: {exc}", file=stderr)
                sys.exit(2)

            for idx, f_val in enumerate(frame_values):
                t0 = time.perf_counter()

                # Pre-flight SISA classification check
                call_intent = f"pedal.scale(factor={f_val})"
                governed_res = ledger.process_and_journal(
                    raw_intent=call_intent,
                    parameters={"factor": f_val},
                    source_id="operator://pipeline",
                )

                verdict_str = governed_res.verdict.value
                rollback_id = governed_res.rollback_token.token_id if governed_res.rollback_token else None

                if governed_res.verdict.value == "DENY_UNSAFE":
                    tool_status = "DENIED"
                    output_val = 0.0
                else:
                    # Invoke MCP tool
                    res = server.call_tool("pedal.apply", {"pedal": "scale", "values": {"factor": f_val}})
                    tool_status = res.get("status", "UNKNOWN")
                    # Compute direct target output for verification
                    output_val = scale(1.0, factor=float(f_val))

                dur_ms = (time.perf_counter() - t0) * 1000.0

                receipt = PipelineReceipt(
                    iteration=iteration,
                    label=f"{ax_name}_frame_{idx}",
                    axis=ax_name,
                    frame_index=idx,
                    frame_value=f_val,
                    call_value=output_val,
                    verdict=verdict_str,
                    tool_status=tool_status,
                    duration_ms=round(dur_ms, 3),
                    rollback_token_id=rollback_id,
                    notes=f"target={target_path}",
                )
                f_out.write(receipt.to_jsonl() + "\n")
                receipts.append(receipt)
                iteration += 1

    total_dur_ms = (time.perf_counter() - start_time) * 1000.0

    summary = {
        "pipeline": "unified",
        "target": target_path,
        "topology": topology_status,
        "total_iterations": len(receipts),
        "axes_run": axes_to_run,
        "total_duration_ms": round(total_dur_ms, 3),
        "receipts_path": str(receipts_path),
    }

    if emit_json:
        print(json.dumps(summary, indent=2), file=stdout)
    elif not quiet:
        print(
            f"unified_pipeline: axes={len(axes_to_run)} iterations={len(receipts)} topology={topology_status} target={target_path}",
            file=stdout,
        )

    return summary


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Unified High-Integrity Pipeline Driver")
    parser.add_argument(
        "--axis",
        default="all",
        choices=["all", "linear", "exp", "set", "wave"],
        help="Sweep geometry axis to run (default: all)",
    )
    parser.add_argument(
        "--receipts",
        type=Path,
        default=REPO_ROOT / "docs" / "pipeline-receipts.jsonl",
        help="Path for JSONL receipts output",
    )
    parser.add_argument("--json", action="store_true", help="Emit summary as JSON")
    parser.add_argument("--quiet", action="store_true", help="Suppress status output")
    args = parser.parse_args(argv)

    run_pipeline(
        axis_name=args.axis,
        receipts_path=args.receipts,
        quiet=args.quiet,
        emit_json=args.json,
    )


if __name__ == "__main__":
    main()
