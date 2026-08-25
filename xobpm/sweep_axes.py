"""Dimensional variant contrast — sweep a callable across multiple expansion geometries.

The board machinery already expands a :class:`~xobpm.sweep.Sweep` over a knob in
:meth:`xobpm.board.Board._axes` — that path is the canonical way to turn one DSL
spec into a batch. This module offers a second, **read-only** surface that does
the same expansion *without* the board, so a Python callable can be exercised
across multiple sweep shapes in one call.

The shape is a **dimensional variant contrast**: the same callable pedal, four
distinct sweep geometries (linear, exp, set, wave) applied to the same knob,
producing a contrast matrix of per-frame outputs. Frame counts diverge by
construction (``5 / 4 / 5 / 8`` for the four reference axes) so the contrast
matrix has a non-trivial shape — that is the point.

Two design rules:

* **No new ``Knob.kind`` value.** ``Knob.kind ∈ {float, int, str, bool}`` is
  load-bearing; ``tests/test_safety.py`` pins it. The expansion here operates
  on a :class:`~xobpm.knob.Knob` + :class:`~xobpm.sweep.Sweep` *pair*; it never
  asks the knob to declare itself a sweep.

* **Clamping is explicit and opt-in.** Sweep endpoints may exceed the knob's
  range; ``Knob.clamp`` pulls them inside instead of raising. This mirrors
  ``xobpm/CLAUDE.md`` invariant #5 ("``Knob.coerce`` raises out of range;
  ``Knob.clamp`` is the opt-in knob-stop, reserved for sweep endpoints and
  harvested defaults").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from xobpm.knob import Knob
from xobpm.sweep import (
    ExpSweep,
    LinearSweep,
    SetSweep,
    Sweep,
    WaveSweep,
)

AXIS_LINEAR: Final[str] = "linear"
AXIS_EXP: Final[str] = "exp"
AXIS_SET: Final[str] = "set"
AXIS_WAVE: Final[str] = "wave"

REFERENCE_AXES: Final[tuple[str, ...]] = (AXIS_LINEAR, AXIS_EXP, AXIS_SET, AXIS_WAVE)


class SweepAxisError(ValueError):
    """A knob/sweep pair could not be expanded, or an axis name is unknown."""


@dataclass(frozen=True, slots=True)
class AxisSpec:
    """One named expansion axis — the pairing of a knob, a sweep, and a label.

    The :attr:`label` is what the contrast matrix keys on; it carries no
    contract beyond identity. ``knob`` provides the type + range; ``sweep``
    provides the values. ``scale`` is the multiplier applied to the sweep
    value before clamping — it lets one axis apply a different magnitude
    without redefining the knob.
    """

    label: str
    knob: Knob
    sweep: Sweep
    scale: float = 1.0


def _clamp_axis_values(knob: Knob, raw_values: tuple[Any, ...]) -> tuple[Any, ...]:
    """Apply :meth:`Knob.clamp` to every value in ``raw_values``.

    ``Knob.clamp`` already does the right thing per kind:
    ``int`` → cast-to-int then clamp (so ``int(0.7) == 0``); ``float`` → clamp
    only (no rounding); ``str`` / ``bool`` pass through unchanged.

    Raises:
        SweepAxisError: the knob kind does not support sweeps.
    """

    if not knob.is_numeric:
        raise SweepAxisError(
            f"knob {knob.name!r} of kind {knob.kind!r} is not sweepable "
            f"(want one of float, int)"
        )
    return tuple(knob.clamp(v) for v in raw_values)


def expand_axis(spec: AxisSpec) -> list[float | int]:
    """Expand one :class:`AxisSpec` into a list of clamped knob values.

    The output is a 1-D list, one entry per sweep step. The ``scale`` factor
    is applied to each sweep value *before* clamping, so a sweep whose
    values exceed the knob's range get pulled inside by ``Knob.clamp``
    rather than raising.
    """

    raw = spec.sweep.values()
    if spec.scale != 1.0:
        scaled = tuple(v * spec.scale for v in raw)
    else:
        scaled = tuple(raw)
    return list(_clamp_axis_values(spec.knob, scaled))


def reference_axis_specs(knob: Knob) -> tuple[AxisSpec, ...]:
    """The four reference axes applied to ``knob`` — the contrast matrix.

    The four sweeps are deliberately different on three axes:

    * **shape** — ``linear`` traces a straight line; ``exp`` a curve; ``set``
      a discrete bag; ``wave`` a sinusoidal oscillation.
    * **range** — three sweeps are bounded ``[0, 1]``; the ``exp`` sweep
      starts at ``0.01`` to avoid the zero boundary.
    * **n** — ``5 / 4 / 5 / 8``. The frame counts diverge, so the matrix has
      a non-trivial shape.

    If ``knob.kind == "int"`` every output is integer; ``float`` outputs
    preserve the sweep's float resolution. Either way, every value is
    inside ``[knob.lo, knob.hi]`` when the knob is bounded.
    """

    if not knob.is_numeric:
        raise SweepAxisError(
            f"reference axes are numeric; knob {knob.name!r} is {knob.kind!r}"
        )
    return (
        AxisSpec(AXIS_LINEAR, knob, LinearSweep(0.0, 1.0, 5)),
        AxisSpec(AXIS_EXP, knob, ExpSweep(0.01, 1.0, 4)),
        AxisSpec(AXIS_SET, knob, SetSweep(items=(0.1, 0.25, 0.5, 0.75, 1.0))),
        AxisSpec(AXIS_WAVE, knob, WaveSweep("sin", 0.0, 1.0, 8)),
    )


def expand_callable_axis(
    *,
    axis_specs: tuple[AxisSpec, ...] | None = None,
    knob: Knob | None = None,
    on_axis: str | None = None,
) -> dict[str, list[float | int]]:
    """Expand the contrast matrix, optionally filtered to a single axis.

    Returns a mapping ``{axis_label: [clamped_values]}``. With no ``on_axis``
    filter, the result carries every reference axis; with ``on_axis="linear"``
    only the linear axis is included.

    Exactly one of ``axis_specs`` or ``knob`` must be supplied. ``knob`` is the
    convenience path: it constructs ``reference_axis_specs(knob)`` internally.
    """

    if axis_specs is None:
        if knob is None:
            raise SweepAxisError("supply either axis_specs or knob")
        axis_specs = reference_axis_specs(knob)
    elif knob is not None:
        raise SweepAxisError("supply axis_specs or knob, not both")

    labels = {spec.label for spec in axis_specs}
    if on_axis is not None and on_axis not in labels:
        raise SweepAxisError(
            f"unknown axis {on_axis!r}; available: {sorted(labels)}"
        )

    out: dict[str, list[float | int]] = {}
    for spec in axis_specs:
        if on_axis is not None and spec.label != on_axis:
            continue
        out[spec.label] = expand_axis(spec)
    return out


__all__ = (
    "AXIS_LINEAR",
    "AXIS_EXP",
    "AXIS_SET",
    "AXIS_WAVE",
    "REFERENCE_AXES",
    "SweepAxisError",
    "AxisSpec",
    "expand_axis",
    "reference_axis_specs",
    "expand_callable_axis",
)
