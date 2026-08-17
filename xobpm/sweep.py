"""Sweeps: one knob setting that expands into many.

A sweep is what makes a board a batch. Where a scalar knob contributes one value,
a swept knob contributes N, and the board takes the product across every swept
knob to produce N concrete parameter frames.

Three shapes, all deterministic and all finite:

``lo~hi@n``        linear ramp, n points inclusive of both ends
``a|b|c``          explicit set, in written order
``sin(lo,hi)@n``   waveform sampled over one period; also ``tri`` and ``saw``

Values are rounded to :data:`PRECISION` decimal places so that golden tests and
emitted plans stay byte-stable across platforms — float ramps otherwise produce
artefacts like ``0.30000000000000004``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Protocol, runtime_checkable

PRECISION: Final[int] = 12

WAVE_SHAPES: Final[frozenset[str]] = frozenset({"sin", "tri", "saw"})

# A single sweep may not expand past this. It is a guard against a typo like
# `0~1@100000` quietly producing a plan nobody wanted; the board-level cap in
# xobpm.board bounds the product across knobs.
MAX_POINTS: Final[int] = 4096


class SweepError(ValueError):
    """A sweep could not be built."""


def _round(value: float) -> float:
    out = round(value, PRECISION)
    # Normalise -0.0 to 0.0 so emitted plans compare equal.
    return 0.0 if out == 0 else out


def _fmt(value: float) -> str:
    """Format a bound for display without gaining a spurious ``.0``.

    Endpoints are stored as floats, but ``0~127@4`` must render back as it was
    written or a stored rig would rewrite itself on every load.
    """
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


@runtime_checkable
class Sweep(Protocol):
    """Anything that expands one knob setting into an ordered list of values."""

    def values(self) -> list[Any]: ...

    def to_dict(self) -> dict[str, Any]: ...

    def render(self) -> str: ...


@dataclass(frozen=True, slots=True)
class ExpSweep:
    """``lo^hi@n`` — n points from lo to hi inclusive on an exponential/logarithmic curve."""

    lo: float
    hi: float
    n: int

    def __post_init__(self) -> None:
        if self.n < 1:
            raise SweepError(f"exp sweep needs at least 1 point, got {self.n}")
        if self.n > MAX_POINTS:
            raise SweepError(f"exp sweep of {self.n} points exceeds MAX_POINTS={MAX_POINTS}")
        if (self.lo <= 0 and self.hi > 0) or (self.lo > 0 and self.hi <= 0):
            raise SweepError("exp sweep bounds must both have the same sign")
        if self.lo == 0 or self.hi == 0:
            raise SweepError("exp sweep bounds cannot be zero")

    def values(self) -> list[float]:
        if self.n == 1:
            return [_round(self.lo)]
        sign = 1 if self.lo > 0 else -1
        log_lo = math.log(abs(self.lo))
        log_hi = math.log(abs(self.hi))
        step = (log_hi - log_lo) / (self.n - 1)
        vals = [_round(sign * math.exp(log_lo + i * step)) for i in range(self.n)]
        vals[-1] = _round(self.hi)
        return vals

    def to_dict(self) -> dict[str, Any]:
        return {"sweep": "exp", "lo": self.lo, "hi": self.hi, "n": self.n}

    def render(self) -> str:
        return f"{_fmt(self.lo)}^{_fmt(self.hi)}@{self.n}"


@dataclass(frozen=True, slots=True)
class LinearSweep:
    """``lo~hi@n`` — n points from lo to hi inclusive.

    ``n == 1`` yields ``[lo]``, which makes a one-point sweep a legal way to
    write a scalar without changing the board's shape.
    """

    lo: float
    hi: float
    n: int

    def __post_init__(self) -> None:
        if self.n < 1:
            raise SweepError(f"linear sweep needs at least 1 point, got {self.n}")
        if self.n > MAX_POINTS:
            raise SweepError(f"linear sweep of {self.n} points exceeds MAX_POINTS={MAX_POINTS}")

    def values(self) -> list[float]:
        if self.n == 1:
            return [_round(self.lo)]
        step = (self.hi - self.lo) / (self.n - 1)
        vals = [_round(self.lo + i * step) for i in range(self.n)]
        vals[-1] = _round(self.hi)
        return vals

    def to_dict(self) -> dict[str, Any]:
        return {"sweep": "linear", "lo": self.lo, "hi": self.hi, "n": self.n}

    def render(self) -> str:
        return f"{_fmt(self.lo)}~{_fmt(self.hi)}@{self.n}"


@dataclass(frozen=True, slots=True)
class SetSweep:
    """``a|b|c`` — an explicit set of values, in written order.

    Order is preserved rather than sorted: an operator writing ``0.9|0.1`` is
    expressing a priority, not a set.
    """

    items: tuple[Any, ...]

    def __post_init__(self) -> None:
        if not self.items:
            raise SweepError("set sweep needs at least one value")
        if len(self.items) > MAX_POINTS:
            raise SweepError(f"set sweep of {len(self.items)} values exceeds MAX_POINTS={MAX_POINTS}")

    def values(self) -> list[Any]:
        return list(self.items)

    def to_dict(self) -> dict[str, Any]:
        return {"sweep": "set", "items": list(self.items)}

    def render(self) -> str:
        return "|".join(str(item) for item in self.items)


@dataclass(frozen=True, slots=True)
class WaveSweep:
    """``shape(lo,hi)@n`` — a waveform sampled over exactly one period.

    Unlike a linear ramp this returns to its starting neighbourhood, which is
    what you want when the batch is meant to explore a range and come back
    rather than march one way.
    """

    shape: str
    lo: float
    hi: float
    n: int

    def __post_init__(self) -> None:
        if self.shape not in WAVE_SHAPES:
            raise SweepError(f"unknown wave shape {self.shape!r} (want one of {sorted(WAVE_SHAPES)})")
        if self.n < 1:
            raise SweepError(f"wave sweep needs at least 1 point, got {self.n}")
        if self.n > MAX_POINTS:
            raise SweepError(f"wave sweep of {self.n} points exceeds MAX_POINTS={MAX_POINTS}")

    def values(self) -> list[float]:
        span = self.hi - self.lo
        out: list[float] = []
        for i in range(self.n):
            phase = i / self.n  # one full period across n samples, exclusive of the repeat
            out.append(_round(self.lo + span * self._unit(phase)))
        return out

    def _unit(self, phase: float) -> float:
        """Map a phase in [0,1) onto [0,1] for this shape."""
        match self.shape:
            case "sin":
                return 0.5 + 0.5 * math.sin(2 * math.pi * phase)
            case "tri":
                return 2 * phase if phase < 0.5 else 2 * (1 - phase)
            case _:  # saw
                return phase

    def to_dict(self) -> dict[str, Any]:
        return {"sweep": "wave", "shape": self.shape, "lo": self.lo, "hi": self.hi, "n": self.n}

    def render(self) -> str:
        return f"{self.shape}({_fmt(self.lo)},{_fmt(self.hi)})@{self.n}"


def sweep_from_dict(data: dict[str, Any]) -> Sweep:
    """Rebuild a sweep from its serialized form."""
    match data.get("sweep"):
        case "linear":
            return LinearSweep(lo=float(data["lo"]), hi=float(data["hi"]), n=int(data["n"]))
        case "exp":
            return ExpSweep(lo=float(data["lo"]), hi=float(data["hi"]), n=int(data["n"]))
        case "set":
            return SetSweep(items=tuple(data["items"]))
        case "wave":
            return WaveSweep(
                shape=str(data["shape"]),
                lo=float(data["lo"]),
                hi=float(data["hi"]),
                n=int(data["n"]),
            )
        case other:
            raise SweepError(f"unknown sweep type {other!r}")
