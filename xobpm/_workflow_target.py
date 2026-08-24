"""Pure-function targets for the custom-workflow demo.

These functions exist so :mod:`scripts.custom_workflow` has a clean, in-workspace,
module-level callable to wrap via :func:`xobpm.callables.fx_pedal`. Both survive
:meth:`xobpm.callables.dotted_target` round-trip and are deterministic — the same
inputs always produce the same output.

Two pure functions:

* :func:`scale` — a single-axis linear transform ``value * factor``. Sweeping
  ``value`` over a range while holding ``factor`` constant traces a ray through
  the output surface. Sweeping ``factor`` for a fixed ``value`` traces a
  parametric ramp.
* :func:`blend` — two-input mix ``a * (1 - mix) + b * mix``. Sweeping ``mix``
  over ``[0, 1]`` is the canonical linear-interpolation contrast; the output
  is bounded by ``min(a, b)`` and ``max(a, b)``.

Why a dedicated module rather than reusing :mod:`xobpm.spatial` /
:mod:`xobpm.chain`: those modules have richer signatures and side-effectful
imports. A leading-underscore test/example seam keeps the custom-workflow
target obviously a *target*, not an *internal helper that happens to work*.
"""

from __future__ import annotations


def scale(value: float, *, factor: float = 1.0) -> float:
    """Return ``value * factor``.

    Both parameters are sweepable as floats. ``factor`` defaults to 1.0 — a
    neutral value, so omitting it leaves the output equal to the input.
    """

    return value * factor


def blend(a: float, b: float, *, mix: float = 0.5) -> float:
    """Return ``a * (1 - mix) + b * mix``.

    ``mix`` is a clamped-in-[0, 1] knob; ``a`` and ``b`` are open-range floats.
    At ``mix == 0.0`` the output is ``a``; at ``mix == 1.0`` it is ``b``.
    """

    return a * (1.0 - mix) + b * mix


__all__ = ("scale", "blend")
