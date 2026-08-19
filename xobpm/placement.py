"""Placement: the time axis.

xobpm already discretizes the *value* axis — ``apparat_bridge``'s ``quantize``
phase turns continuous parameter sweeps into deterministic frame matrices, which
is a weights-and-biases concern: how much. This module adds the orthogonal axis:
*when*. A :class:`Frame` carries an ordinal ``index`` and nothing temporal, so
placement is a new coordinate rather than a reinterpretation of an existing one.
The two compose — a frame can be quantized in value and placed in time at once.

Why events are placed *early*
-----------------------------

A source with a long tail — whether structural (a pad, a cymbal) or acquired
downstream (reverb decay, delay feedback) — has its *perceived* attack later than
its sample start, because the ear locates the onset in the body of the sound
rather than at its first sample. Placing such an event exactly on the grid makes
it *sound* late. Leading it slightly puts the heard transient on the grid.

That is why the displacement here is a measurement, not a taste knob: the lead is
derived from how much of the grid step the tail actually occupies. A short tail
gets almost no lead; a tail that fills or overruns its step gets the configured
maximum.

Bounds
------

The lead is capped as a fraction of the grid step (``lead_bias``), never as an
absolute time, so the placement cannot cross into the previous step no matter how
long the tail is. It is also floored at zero — nothing is placed before the start
of the timeline. Both bounds are explicit and total, in the same spirit as
``Board.resolve``'s refuse-don't-truncate contract.

``tail_s`` is an explicit input here. Reading it automatically off another
pedal's ``decay`` would be cross-pedal frame passing, which this package
deliberately does not do (see the "Pedals are independent" scope decision); the
operator supplies it, or a caller that has already measured it passes it in.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

from .binding import PhraseBinding
from .knob import Knob
from .pedal import Pedal
from .sweep import Sweep

#: Grid divisions, expressed as a fraction of a whole note. Straight and triplet
#: subdivisions only — this is a placement grid, not a notation system.
#:
#: Keys are bare denominators (``"16"`` reads as a sixteenth), with ``T`` marking
#: a triplet. The conventional ``"1/16"`` spelling is deliberately avoided: the
#: chain DSL already uses ``/`` to separate pedals, so a slash inside a value
#: would split the step mid-parse. Naming around the existing grammar keeps the
#: knob a plain scalar and needs no parser change.
GRID_DIVISIONS: Final[dict[str, float]] = {
    "4": 1 / 4,
    "8": 1 / 8,
    "8D": 3 / 16,
    "8T": 1 / 12,
    "16": 1 / 16,
    "16D": 3 / 32,
    "16T": 1 / 24,
    "32": 1 / 32,
}

#: The dotted-eighth bounce cycle.
#:
#: A dotted eighth spans three sixteenth-units, so four of them close on twelve
#: units — three quarter notes, not four. That deliberate shortfall against the
#: 4/4 bar is the whole point: the grid walks one quarter note earlier each bar
#: and only re-lands on the downbeat every third bar. Fed to a stereo pair
#: (pan / delay / echo) it is what produces the ping-pong bounce organically,
#: rather than by alternating channels on a straight grid.
DOTTED_CYCLE_STEPS: Final[int] = 4
DOTTED_CYCLE_UNITS: Final[int] = 12
#: Sixteenth-units spanned by one dotted-eighth step.
DOTTED_STEP_UNITS: Final[int] = 3
#: Bars the dotted grid takes to realign with a 4/4 downbeat.
DOTTED_REALIGN_BARS: Final[int] = 3
REALIGN_STEPS: Final[int] = 16

#: A whole note lasts this many quarter-note beats.
BEATS_PER_WHOLE: Final[float] = 4.0

DEFAULT_DIVISION: Final[str] = "16"
DEFAULT_BPM: Final[float] = 120.0
DEFAULT_LEAD_BIAS: Final[float] = 0.25

MIN_BPM: Final[float] = 20.0
MAX_BPM: Final[float] = 300.0
MAX_TAIL_S: Final[float] = 30.0
#: Hard ceiling on ``lead_bias``. Half a grid step is the point at which an event
#: would sit closer to the previous grid position than its own.
MAX_LEAD_BIAS: Final[float] = 0.5


class PlacementError(ValueError):
    """Raised when a placement cannot be computed from the given inputs."""


def division_seconds(division: str, bpm: float) -> float:
    """Length of one grid step, in seconds.

    Args:
        division: A key of :data:`GRID_DIVISIONS`, e.g. ``"16"`` for a sixteenth.
        bpm: Tempo in quarter-note beats per minute.

    Raises:
        PlacementError: Unknown division, or a tempo outside ``[20, 300]``.
    """
    if division not in GRID_DIVISIONS:
        raise PlacementError(
            f"unknown division {division!r} (want one of {', '.join(sorted(GRID_DIVISIONS))})"
        )
    if not MIN_BPM <= bpm <= MAX_BPM:
        raise PlacementError(f"bpm {bpm} outside [{MIN_BPM}, {MAX_BPM}]")
    seconds_per_whole = BEATS_PER_WHOLE * 60.0 / bpm
    return GRID_DIVISIONS[division] * seconds_per_whole


def tail_saturation(tail_s: float, step_s: float) -> float:
    """How much of one grid step the tail occupies, clamped to ``[0, 1]``.

    This is the adaptive measurement the lead is derived from. A tail that
    overruns its step saturates at ``1.0`` rather than growing without bound.

    Args:
        tail_s: Tail length in seconds — structural decay, or decay acquired
            from downstream effects.
        step_s: Grid step length in seconds, from :func:`division_seconds`.

    Raises:
        PlacementError: Negative tail, or a non-positive step.
    """
    if tail_s < 0:
        raise PlacementError(f"tail_s {tail_s} is negative")
    if step_s <= 0:
        raise PlacementError(f"step_s {step_s} must be positive")
    return min(1.0, tail_s / step_s)


def lead_seconds(
    tail_s: float,
    step_s: float,
    lead_bias: float = DEFAULT_LEAD_BIAS,
    window_s: float | None = None,
) -> float:
    """How far ahead of its grid position an event should be placed, in seconds.

    Two different lengths are at work here, and conflating them was a real bug:

    * ``step_s`` bounds *how much* lead is available. The lead can never exceed
      ``step_s * lead_bias``, so an event cannot drift into the previous step.
    * ``window_s`` is what the tail is *measured against* — the reference the
      saturation curve is drawn over.

    Defaulting ``window_s`` to ``step_s`` makes the curve useless for the
    material this module was written for. A dotted eighth at 120bpm is 0.375s,
    while ``reverb_shimmer.decay`` runs 0.5-12.0s: every real decay exceeds one
    step, saturation pins at 1.0, and the lead becomes a constant. Pass the span
    the pattern actually occupies — see :func:`realign_window` — and the same
    tails spread across the full range instead.

    Args:
        tail_s: Tail length in seconds.
        step_s: Grid step length in seconds. Bounds the lead.
        lead_bias: Maximum lead as a fraction of one grid step.
        window_s: Reference length the tail is measured against. Defaults to
            ``step_s``, which only suits tails shorter than one step.

    Raises:
        PlacementError: ``lead_bias`` outside ``[0, 0.5]``, or bad tail/step.
    """
    if not 0.0 <= lead_bias <= MAX_LEAD_BIAS:
        raise PlacementError(f"lead_bias {lead_bias} outside [0.0, {MAX_LEAD_BIAS}]")
    reference = step_s if window_s is None else window_s
    return step_s * tail_saturation(tail_s, reference) * lead_bias


def realign_window(bpm: float = DEFAULT_BPM) -> float:
    """The span the dotted grid takes to realign with the downbeat, in seconds.

    Sixteen dotted steps — three bars. This is the musically meaningful
    reference for measuring a long tail: a decay is "long" relative to the
    pattern it sits in, not relative to one step of it.
    """
    return REALIGN_STEPS * division_seconds("8D", bpm)


@dataclass(frozen=True, slots=True)
class Placement:
    """One event's resolved position on the timeline.

    Args:
        index: Which grid step this event belongs to, zero-based.
        nominal_s: Where the grid step sits, in seconds from the start.
        lead_s: How far ahead of ``nominal_s`` the event was displaced.
        placed_s: The final position — ``nominal_s - lead_s``, floored at zero.
        division: The grid division used.
        saturation: The tail measurement that produced ``lead_s``, in ``[0, 1]``.
    """

    index: int
    nominal_s: float
    lead_s: float
    placed_s: float
    division: str
    saturation: float

    @property
    def displaced(self) -> bool:
        """Whether this event actually moved off its grid position."""
        return self.lead_s > 0.0

    def to_dict(self) -> dict[str, float | int | str | bool]:
        return {
            "index": self.index,
            "nominal_s": self.nominal_s,
            "lead_s": self.lead_s,
            "placed_s": self.placed_s,
            "division": self.division,
            "saturation": self.saturation,
            "displaced": self.displaced,
        }


def place_event(
    index: int,
    *,
    division: str = DEFAULT_DIVISION,
    bpm: float = DEFAULT_BPM,
    tail_s: float = 0.0,
    lead_bias: float = DEFAULT_LEAD_BIAS,
) -> Placement:
    """Place one event on the grid, led by its own tail.

    Args:
        index: Grid step index, zero-based.
        division: Grid division key, e.g. ``"16"`` for a sixteenth.
        bpm: Tempo in quarter-note beats per minute.
        tail_s: Tail length in seconds. Zero means no lead at all.
        lead_bias: Maximum lead as a fraction of one grid step.

    Raises:
        PlacementError: Negative index, or any invalid parameter.
    """
    if index < 0:
        raise PlacementError(f"index {index} is negative")
    step_s = division_seconds(division, bpm)
    nominal_s = index * step_s
    window_s = realign_window(bpm)
    lead_s = lead_seconds(tail_s, step_s, lead_bias, window_s=window_s)
    return Placement(
        index=index,
        nominal_s=nominal_s,
        lead_s=lead_s,
        # Floored at zero: nothing is placed before the start of the timeline.
        placed_s=max(0.0, nominal_s - lead_s),
        division=division,
        saturation=tail_saturation(tail_s, window_s),
    )


def place_sequence(
    steps: int,
    *,
    division: str = DEFAULT_DIVISION,
    bpm: float = DEFAULT_BPM,
    tail_s: float = 0.0,
    lead_bias: float = DEFAULT_LEAD_BIAS,
) -> list[Placement]:
    """Place ``steps`` consecutive events on the grid.

    Args:
        steps: How many grid steps to place. Must be positive.

    Raises:
        PlacementError: Non-positive ``steps``, or any invalid parameter.
    """
    if steps <= 0:
        raise PlacementError(f"steps {steps} must be positive")
    return [
        place_event(i, division=division, bpm=bpm, tail_s=tail_s, lead_bias=lead_bias)
        for i in range(steps)
    ]


def dotted_cycle(bpm: float = DEFAULT_BPM, lead_bias: float = 0.0, tail_s: float = 0.0) -> list[Placement]:
    """The four-step dotted-eighth bounce cycle.

    Closes on :data:`DOTTED_CYCLE_UNITS` sixteenth-units rather than sixteen, so
    the pattern walks against the bar instead of sitting on it. Pass a non-zero
    ``tail_s`` to lead each hit by its own decay, which keeps the bounce legible
    once pan, delay and echo lengthen the tails.

    Args:
        bpm: Tempo in quarter-note beats per minute.
        lead_bias: Maximum lead as a fraction of one dotted step. Defaults to
            zero — the cycle's geometry is the effect; displacement is optional
            on top of it.
        tail_s: Tail length the lead is measured against.
    """
    return place_sequence(
        DOTTED_CYCLE_STEPS, division="8D", bpm=bpm, tail_s=tail_s, lead_bias=lead_bias
    )


def placement_knobs() -> tuple[Knob, ...]:
    """The placement parameters, as typed knobs.

    Every one is a plain scalar, so the existing chain DSL addresses them
    without any additional grammar.
    """
    return (
        Knob(
            "division",
            kind="str",
            default=DEFAULT_DIVISION,
            doc="grid division: " + ", ".join(sorted(GRID_DIVISIONS)),
        ),
        Knob(
            "bpm",
            kind="float",
            lo=MIN_BPM,
            hi=MAX_BPM,
            default=DEFAULT_BPM,
            unit="bpm",
            doc="tempo in quarter-note beats per minute",
        ),
        Knob(
            "tail_s",
            kind="float",
            lo=0.0,
            hi=MAX_TAIL_S,
            default=0.0,
            unit="s",
            doc="tail length the lead is measured against",
        ),
        Knob(
            "lead_bias",
            kind="float",
            lo=0.0,
            hi=MAX_LEAD_BIAS,
            default=DEFAULT_LEAD_BIAS,
            unit="ratio",
            doc="maximum lead as a fraction of one grid step",
        ),
    )


def make_placement_pedal(name: str = "placement") -> Pedal:
    """Build the placement pedal.

    Bound to a :class:`~xobpm.binding.PhraseBinding`: placement renders a
    position, it does not act, so the pedal is non-mutating by construction
    rather than by assertion.
    """
    return Pedal(
        name=name,
        knobs=placement_knobs(),
        binding=PhraseBinding(
            template="{division}@{bpm}bpm tail={tail_s}s lead={lead_bias}",
            dialect="xobpm.placement",
        ),
        doc="Places events on a grid, led by their own tail length.",
        mutates=False,
        source="hand",
    )

# ──────────────────────── automation ───────────────────────────────────────

def calculate_curve_value(
    t: float,
    weights: tuple[float, ...],
    biases: tuple[float, ...],
    durations: tuple[float, ...],
    shape: str = "linear",
) -> float:
    """
    Calculates the value of a 4-phase automation curve at time t [0, 1].

    The value is a weighted sum of the phase functions, biased by the
    architecture constraints.

    Args:
        t: Current time in the sequence, normalized to [0, 1].
        weights: Weights for each of the 4 phases.
        biases: Biases for each of the 4 phases.
        durations: Duration of each phase (must sum to 1.0).
        shape: The transition shape (``"linear"`` or ``"sine"``).

    Returns:
        The computed value for the current time.
    """
    val = 0.0
    current_t = 0.0
    for i in range(min(len(weights), 4)):
        d = durations[i]
        if t >= current_t and t < current_t + d:
            # Local phase time [0, 1]
            local_t = (t - current_t) / d if d > 0 else 0.0

            if shape == "sine":
                # Use a half-sine wave for the transition: sin(pi * t)
                # This creates a smooth bloom/recede.
                factor = math.sin(math.pi * local_t)
            else:
                # Linear ramp
                factor = local_t

            val = weights[i] * factor + biases[i]
            break
        current_t += d
    return val


@dataclass(frozen=True, slots=True)
class AutomationCurve:
    """
    An architecture-constrained automation curve for placement.

    Instead of a raw function, it uses weights and biases across 4 phases
    to define the curve's shape.
    """
    weights: tuple[float, ...] = (1.0, 0.0, -1.0, 0.0)
    biases: tuple[float, ...] = (0.0, 1.0, 1.0, 0.0)
    durations: tuple[float, ...] = (0.25, 0.25, 0.25, 0.25)
    shape: str = "sine"
    enabled: bool = True
    offset: float = 0.0  # 'redirection' constraint: shifts the curve start
    jitter: float = 0.0   # 'wildcard' constraint: randomizes transition points

    def resolve(self, t: float) -> float:
        """Resolves the curve value at time t [0, 1]."""
        if not self.enabled:
            return 0.0

        # Apply redirection (offset)
        shifted_t = (t + self.offset) % 1.0

        # Jitter would normally happen here by modifying durations,
        # but for a deterministic resolve, we use it as a value bias.
        val = calculate_curve_value(
            shifted_t, self.weights, self.biases, self.durations, shape=self.shape
        )
        return val + self.jitter

    def __add__(self, other: AutomationCurve) -> AutomationCurve:
        """'pipe' constraint: Sums two curves together."""
        return AutomationCurve(
            weights=tuple(a + b for a, b in zip(self.weights, other.weights, strict=False)),
            biases=tuple(a + b for a, b in zip(self.biases, other.biases, strict=False)),
            durations=self.durations, # Assume shared time-base
            shape=self.shape,
            enabled=self.enabled or other.enabled,
            offset=self.offset,
            jitter=self.jitter + other.jitter,
        )


@dataclass(frozen=True, slots=True)
class CurveSweep(Sweep):
    """A sweep that expands via an AutomationCurve over N points."""
    curve: AutomationCurve
    n: int

    def __post_init__(self) -> None:
        if self.n < 1:
            raise ValueError("CurveSweep needs at least 1 point")

    def values(self) -> list[float]:
        return [self.curve.resolve(i / max(1, self.n - 1)) for i in range(self.n)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sweep": "curve",
            "curve": self.curve.to_dict() if hasattr(self.curve, "to_dict") else str(self.curve),
            "n": self.n
        }

    def render(self) -> str:
        return f"curve({self.curve})@{self.n}"
