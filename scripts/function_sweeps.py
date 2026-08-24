#!/usr/bin/env python3
"""Print the dimensional variant contrast matrix for a callable pedal.

Drives :func:`xobpm.sweep_axes.expand_callable_axis` over the four reference
axes (linear, exp, set, wave) and prints a contrast table — one row per
expanded value, four columns (one per axis). The output is *observational*;
nothing in here mutates state.

The same shape is exposed via ``--json`` for downstream consumers that want
the matrix as a mapping. The exit code is always 0 unless the axis name is
unknown, in which case ``argparse`` exits 2 before this script runs.

::

    unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
    python scripts/function_sweeps.py                  # all four axes
    python scripts/function_sweeps.py --axis wave      # one axis
    python scripts/function_sweeps.py --json           # JSON contrast matrix

Closing stderr footer (when ``--quiet`` is not set)::

    function_sweeps: axes=4 frames=22 shapes={linear=5,exp=4,set=5,wave=8}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(REPO_ROOT))

from xobpm._workflow_target import scale  # noqa: E402
from xobpm.knob import Knob  # noqa: E402
from xobpm.sweep_axes import (  # noqa: E402
    REFERENCE_AXES,
    SweepAxisError,
    expand_callable_axis,
)

stdout = sys.stdout
stderr = sys.stderr


@dataclass(frozen=True, slots=True)
class ContrastRow:
    """One (axis, frame_index, value, callable_output) row."""

    axis: str
    frame_index: int
    value: float | int
    output: float | int


def contrast_matrix(knob: Knob, on_axis: str | None = None) -> list[ContrastRow]:
    """Build the contrast matrix: every reference axis, every sweep value, output of ``scale``."""

    expanded = expand_callable_axis(knob=knob, on_axis=on_axis)
    rows: list[ContrastRow] = []
    for axis_name, values in expanded.items():
        for index, value in enumerate(values):
            # scale(value=1.0, factor=value) = value — by construction the
            # output equals the expanded value, so the contrast table is a
            # transparent probe of the sweep geometry rather than of the
            # callable. That is the point: dimensional variant contrast
            # isolates the sweep shape.
            output = scale(1.0, factor=float(value))
            rows.append(ContrastRow(axis_name, index, value, output))
    return rows


def render_human(rows: list[ContrastRow], on_axis: str | None) -> None:
    """Print the contrast matrix as a fixed-width table on stdout."""

    print("=== FUNCTION SWEEPS — DIMENSIONAL VARIANT CONTRAST ===", file=stdout)
    if on_axis is not None:
        print(f"axis={on_axis} (filtered)", file=stdout)
    else:
        print("axes=linear,exp,set,wave (all four)", file=stdout)
    print("", file=stdout)

    by_axis: dict[str, list[ContrastRow]] = {}
    for row in rows:
        by_axis.setdefault(row.axis, []).append(row)

    for axis_name in (on_axis,) if on_axis else REFERENCE_AXES:
        axis_rows = by_axis.get(axis_name, [])
        if not axis_rows:
            print(f"  {axis_name}: (no rows)", file=stdout)
            continue
        print(f"  axis={axis_name} frames={len(axis_rows)}", file=stdout)
        print(
            f"    {'frame':>5}  {'value':>10}  {'output':>10}",
            file=stdout,
        )
        for row in axis_rows:
            print(
                f"    {row.frame_index:>5}  {row.value:>10.4f}  {row.output:>10.4f}",
                file=stdout,
            )
        print("", file=stdout)


def render_json(rows: list[ContrastRow]) -> None:
    """Print the contrast matrix as JSON on stdout."""

    by_axis: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_axis.setdefault(row.axis, []).append(
            {
                "frame_index": row.frame_index,
                "value": row.value,
                "output": row.output,
            }
        )
    report: dict[str, Any] = {
        "axes": by_axis,
        "axis_count": len(by_axis),
        "frame_count": len(rows),
    }
    print(json.dumps(report, indent=2, sort_keys=True), file=stdout)


def render_summary(rows: list[ContrastRow], on_axis: str | None, quiet: bool) -> None:
    """Closing stderr footer mirroring scripts/demo_classes.py."""

    if quiet:
        return
    by_axis: dict[str, int] = {}
    for row in rows:
        by_axis[row.axis] = by_axis.get(row.axis, 0) + 1
    if on_axis is not None:
        shapes = f"{on_axis}={by_axis.get(on_axis, 0)}"
        print(
            f"function_sweeps: axes=1 frames={len(rows)} shapes={shapes}",
            file=stderr,
        )
    else:
        shapes = ",".join(f"{a}={by_axis.get(a, 0)}" for a in REFERENCE_AXES)
        print(
            f"function_sweeps: axes={len(by_axis)} frames={len(rows)} shapes={shapes}",
            file=stderr,
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--axis",
        choices=REFERENCE_AXES,
        default=None,
        help="filter to a single axis (default: all four)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit JSON contrast matrix instead of the human-readable table",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the closing summary on stderr",
    )
    args = parser.parse_args(argv)

    knob = Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0)
    try:
        rows = contrast_matrix(knob, on_axis=args.axis)
    except SweepAxisError as exc:
        print(f"function_sweeps: {exc}", file=stderr)
        return 2

    if args.json:
        render_json(rows)
    else:
        render_human(rows, args.axis)

    render_summary(rows, args.axis, args.quiet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
