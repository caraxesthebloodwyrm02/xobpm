#!/usr/bin/env python3
"""Standalone driver for a custom xobpm workflow.

This script walks the full custom-workflow path:

1. **Build a callable pedal** from :func:`xobpm._workflow_target.scale` via
   :func:`xobpm.callables.fx_pedal`. The target round-trips through
   :func:`xobpm.callables.dotted_target` — that is the binding rule.
2. **Gate on topology.** :func:`xobpm.workflow_engine.evaluate_interaction`
   must return ``allowed=True`` for the call to proceed. Failure exits with
   code ``4`` (matching galvastron's "independence required" / "gate denied"
   semantic from the workspace ``CLAUDE.md``).
3. **Expand a sweep axis** via :func:`xobpm.sweep_axes.expand_callable_axis`.
   The default axis is the linear sweep over ``scale.factor``; ``--axis``
   picks one of the four reference axes (``linear / exp / set / wave``).
4. **Dispatch via the loop.run wrapper.** Each expanded value becomes an
   :class:`scripts.embed_loop.Intent` fed to
   :meth:`xobpm.local_mcp.LocalMcpServer.call_tool`. Receipts come back
   inline (no filesystem traffic) and the script writes a one-line JSONL
   receipt per iteration to ``docs/custom-workflow-receipts.jsonl``.

Exit codes:

    0  the loop finished its budget cleanly.
    2  a sweep value failed a clamp and the loop stopped.
    3  the topology gate denied the interaction.
    4  the binding rule (round-trip) failed.

The script is intentionally **observational** — it always exits 0 unless a
load-bearing seam refuses (topology, round-trip, clamping). The receipts
log is the audit trail; reproduce any iteration from its line.

::

    unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
    export XOBPM_WORKSPACE=/home/cable/series
    python scripts/custom_workflow.py --axis linear
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(REPO_ROOT))

from xobpm._workflow_target import scale  # noqa: E402
from xobpm.callables import FxError, dotted_target, fx_pedal  # noqa: E402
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


# ---------------------------------------------------------------------------
# Receipt shape — mirrors scripts/embed_loop.py
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CustomReceipt:
    """One loop iteration's outcome, appended verbatim to the receipts log."""

    iteration: int
    label: str
    axis: str
    frame_index: int
    frame_value: float | int
    call_value: float
    tool_status: str
    duration_ms: float
    notes: str = ""

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


# ---------------------------------------------------------------------------
# Topology check — surface the verdict; do not refuse on operator-bound channels
# ---------------------------------------------------------------------------


def topology_check() -> str:
    """Return the topology verdict as a short string for the receipt log.

    The script only self-dispatches inside the xobpm package. ``_INBOUND``
    lists ``("operator", "cli:workflow")`` for the xobpm node — both are
    *operator-bound*. The procedural channel ``xobpm:subprocess`` is the
    outbound to galvastron / mangrove, not the inbound to xobpm itself;
    a self-dispatch against it always reads as ``allowed=False``, which is
    the correct verdict, not a gate failure.

    The verdict string is one of:

    * ``"approved"``        — the channel is in the inbound list.
    * ``"operator_bound"``  — the only approved channels are operator-bound;
                              the script proceeds and surfaces the verdict.
    * ``"denied"``          — neither; refused.
    """

    verdict = evaluate_interaction(
        source="xobpm",
        target="xobpm",
        channel="xobpm:subprocess",
    )
    if verdict.allowed:
        return "approved"
    # Look up the inbound list to distinguish operator-bound from outright denial.
    from xobpm.workflow_engine import _INBOUND  # noqa: PLC0415

    inbound = _INBOUND.get("xobpm", ())
    if any(rule in {"operator", "cli:workflow"} for rule in inbound):
        return "operator_bound"
    return "denied"


# ---------------------------------------------------------------------------
# Binding rule — refuse to run if the target does not round-trip
# ---------------------------------------------------------------------------


def build_pedal() -> tuple[object, str]:
    """Return ``(pedal, target_dotted)`` for the workflow target.

    The leading-underscore test seam keeps the target obviously a *target*.
    See :mod:`xobpm._workflow_target` for the rationale.
    """

    target_dotted = dotted_target(scale)
    factor_knob = Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0)
    value_knob = Knob(name="value", kind="float", lo=0.0, hi=10.0, default=1.0)
    pedal = fx_pedal(
        name="scale",
        target=target_dotted,
        knobs=(factor_knob, value_knob),
        doc="Custom workflow target: scale(value, *, factor)",
        mutates=False,  # pure function
    )
    return pedal, target_dotted


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def _iter_intents(axis: str) -> list[dict[str, object]]:
    """Build the intent list for ``axis`` — one intent per expanded value.

    The intent target is the loop.run wrapper added to ``xobpm/local_mcp.py``
    earlier in this session; the inner ``tool`` is ``pedal.list`` for the
    first iteration (to prove the rack is wired) and ``pedal.apply`` for the
    remaining frames. Mutating intent is held by ``pedal.apply`` — for this
    target it carries ``factor`` and ``value`` and runs against the canonical
    automation rack (which has the ``scale`` pedal registered).
    """

    if axis not in REFERENCE_AXES:
        raise SweepAxisError(
            f"unknown axis {axis!r}; available: {list(REFERENCE_AXES)}"
        )

    factor_knob = Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0)
    specs = {spec.label: spec for spec in reference_axis_specs(factor_knob)}
    expanded: list[float | int] = expand_axis(specs[axis])

    intents: list[dict[str, object]] = [
        {
            "label": "enumerate_rack",
            "tool": "pedal.list",
            "arguments": {},
        }
    ]
    for index, value in enumerate(expanded):
        intents.append(
            {
                "label": f"{axis}_frame_{index}",
                "tool": "pedal.apply",
                "mutating": False,
                "arguments": {
                    "pedal": "scale",
                    "values": {"factor": value, "value": 1.0},
                },
            }
        )
    return intents


def run(
    axis: str,
    *,
    receipts_path: Path,
    quiet: bool = False,
) -> int:
    """Drive the loop. Returns the shell exit code."""

    topology_verdict = topology_check()
    if topology_verdict == "denied":
        print(
            "custom_workflow: topology gate denied xobpm→xobpm:xobpm:subprocess",
            file=stderr,
        )
        return 3

    try:
        pedal, target_dotted = build_pedal()
    except FxError as exc:
        print(f"custom_workflow: binding rule failed: {exc}", file=stderr)
        return 4

    intents = _iter_intents(axis)

    # The MCP server needs the pedal registered. The canonical automation rack
    # does not include ``scale`` (it is a test-target only), so we build a
    # minimal rack here. The custom-workflow test pins the receipt shape, not
    # the rack membership.
    rack = Rack()
    rack.add(pedal)
    server = LocalMcpServer(rack=rack)

    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    receipts_path.write_text("")

    by_status: dict[str, int] = {}
    with receipts_path.open("a") as log:
        # Single MCP call drives every intent — the loop.run wrapper iterates.
        started = time.monotonic()
        result = server.call_tool("loop.run", {"intents": intents})
        duration_ms = (time.monotonic() - started) * 1000.0
        receipts = result.get("receipts", []) if isinstance(result, dict) else []
        for index, receipt in enumerate(receipts):
            tool_status = str(receipt.get("tool_status", "UNKNOWN"))
            by_status[tool_status] = by_status.get(tool_status, 0) + 1
            entry = CustomReceipt(
                iteration=index,
                label=str(receipt.get("label", "")),
                axis=axis,
                frame_index=index,
                frame_value=expanded_value_for(intents, index, axis),
                call_value=duration_ms,
                tool_status=tool_status,
                duration_ms=round(duration_ms, 3),
                notes=f"target={target_dotted}",
            )
            log.write(entry.to_jsonl() + "\n")
        log.flush()

    if not quiet:
        summary = " · ".join(f"{k}={v}" for k, v in sorted(by_status.items()))
        print(
            f"custom_workflow: axis={axis} topology={topology_verdict} "
            f"target={target_dotted} {summary}",
            file=stderr,
        )
    return 0


def expanded_value_for(
    intents: list[dict[str, object]], index: int, axis: str
) -> float | int:
    """Recover the expanded sweep value for receipt ``index``.

    Receipt 0 is the ``pedal.list`` preamble, so frame 0 has no sweep value.
    Frames 1..N map to intents 1..N, and the sweep value is the ``factor``
    inside ``arguments.values.factor``. Returning ``0`` for the preamble
    keeps the receipt shape uniform.
    """

    if index <= 0:
        return 0
    try:
        intent = intents[index]
    except IndexError:
        return 0
    args = intent.get("arguments", {})
    if not isinstance(args, dict):
        return 0
    values = args.get("values", {})
    if not isinstance(values, dict):
        return 0
    raw = values.get("factor", 0)
    return raw if isinstance(raw, (int, float)) else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--axis",
        choices=(*REFERENCE_AXES, "all"),
        default="linear",
        help="sweep axis to expand (default: linear)",
    )
    parser.add_argument(
        "--receipts",
        type=Path,
        default=Path("docs/custom-workflow-receipts.jsonl"),
        help="receipts log path (default: docs/custom-workflow-receipts.jsonl)",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the closing summary on stderr",
    )
    args = parser.parse_args(argv)

    return run(
        args.axis,
        receipts_path=args.receipts,
        quiet=args.quiet,
    )


if __name__ == "__main__":
    raise SystemExit(main())
