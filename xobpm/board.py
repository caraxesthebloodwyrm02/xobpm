"""Boards: an ordered chain of pedals that resolves into concrete frames.

A board is the stored artifact — a short spec an operator writes once. Resolving
it against a rack produces :class:`Frame` objects, one per combination of swept
knob values. With no sweeps a board resolves to exactly one frame; with sweeps it
resolves to the product across every swept axis.

Pedals are independent. Each contributes its own namespaced block of parameters
and does not see what earlier pedals set. That keeps resolution total and
order-independent — a board's meaning does not depend on evaluation history.

Expansion is capped. Passing the cap raises with the real count rather than
silently truncating, because a plan that quietly covers less than it claims is
worse than one that refuses to build.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

from .chain import Step, parse_chain, render_chain
from .pedal import Pedal, Rack
from .sweep import Sweep

# Default ceiling on the resolved frame count. Overridable per board and from
# the CLI; there is no unbounded mode.
DEFAULT_MAX_FRAMES = 256


class BoardError(ValueError):
    """A board could not be built or resolved."""


@dataclass(frozen=True, slots=True)
class Frame:
    """One fully-resolved parameter set: every knob of every pedal, scalar.

    Args:
        index: Position in the resolved batch, zero-based.
        values: ``{pedal_name: {knob_name: value}}``, in board order.
        axes: The swept coordinates that produced this frame, ``{"pedal.knob": value}``.
            Empty for an unswept board. This is what makes a batch legible —
            you can tell frames apart by what actually varied.
    """

    index: int
    values: dict[str, dict[str, Any]] = field(default_factory=dict)
    axes: dict[str, Any] = field(default_factory=dict)

    def flat(self) -> dict[str, Any]:
        """Flatten to ``{"pedal.knob": value}``."""
        return {
            f"{pedal}.{knob}": value
            for pedal, knobs in self.values.items()
            for knob, value in knobs.items()
        }

    def label(self) -> str:
        """Short human tag identifying this frame by its swept coordinates."""
        if not self.axes:
            return f"frame-{self.index}"
        parts = "-".join(f"{k.split('.')[-1]}{v}" for k, v in self.axes.items())
        return f"frame-{self.index}-{parts}"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"index": self.index, "values": self.values}
        if self.axes:
            out["axes"] = self.axes
        return out


@dataclass
class Board:
    """A named, ordered chain of pedal invocations."""

    name: str
    steps: tuple[Step, ...] = ()
    doc: str = ""
    max_frames: int = DEFAULT_MAX_FRAMES

    @classmethod
    def from_chain(cls, name: str, chain: str, *, doc: str = "", max_frames: int = DEFAULT_MAX_FRAMES) -> Board:
        return cls(name=name, steps=tuple(parse_chain(chain)), doc=doc, max_frames=max_frames)

    @property
    def chain(self) -> tuple[Step, ...]:
        """Tuple of parsed steps comprising this board's chain."""
        return self.steps

    def frames(self, rack: Rack | None = None) -> list[Frame]:
        """Resolve this board into concrete frames. Uses automation rack if none provided."""
        if rack is None:
            from .automation import build_automation_rack
            rack = build_automation_rack()
        return self.resolve(rack)

    def render_chain(self) -> str:
        return render_chain(list(self.steps))

    def pedals(self, rack: Rack) -> list[Pedal]:
        return [rack.get(step.pedal) for step in self.steps]

    def mutating(self, rack: Rack) -> list[Pedal]:
        """Pedals in this board that block execution. Drives the execute/emit split.

        Delegates to :attr:`Pedal.is_executable` so this agrees with
        ``run.classify``: unbound pedals count here even when explicitly marked
        read-only — an unwired pedal is a wiring gap, not a grant.
        """
        return [p for p in self.pedals(rack) if not p.is_executable]

    def frame_count(self, rack: Rack) -> int:
        """How many frames this board resolves to, without building them."""
        total = 1
        for _, _, sweep in self._axes(rack):
            total *= len(sweep.values())
        return total

    def _axes(self, rack: Rack) -> list[tuple[str, str, Sweep]]:
        """Swept coordinates in deterministic order: step order, then knob order."""
        axes: list[tuple[str, str, Sweep]] = []
        for step in self.steps:
            pedal = rack.get(step.pedal)
            bound = pedal.bind(step)
            for knob in pedal.knobs:
                value = bound.get(knob.name)
                if isinstance(value, Sweep):
                    axes.append((pedal.name, knob.name, value))
        return axes

    def resolve(self, rack: Rack) -> list[Frame]:
        """Expand into concrete frames.

        Raises:
            BoardError: the product exceeds ``max_frames``, or a step does not
                bind cleanly to its pedal.
        """
        bound_steps: list[tuple[Pedal, dict[str, Any]]] = []
        for step in self.steps:
            pedal = rack.get(step.pedal)
            bound_steps.append((pedal, pedal.bind(step)))

        axes = self._axes(rack)
        total = 1
        for _, _, sweep in axes:
            total *= len(sweep.values())

        if total > self.max_frames:
            detail = ", ".join(
                f"{p}.{k}={len(s.values())}" for p, k, s in axes
            )
            raise BoardError(
                f"board {self.name!r} resolves to {total} frames, over max_frames="
                f"{self.max_frames} ({detail}). Narrow a sweep or raise --max-frames "
                f"deliberately; xobpm will not silently truncate a batch."
            )

        if not axes:
            return [self._frame(0, bound_steps, {})]

        value_lists = [sweep.values() for _, _, sweep in axes]
        frames: list[Frame] = []
        for index, combo in enumerate(itertools.product(*value_lists)):
            assignment = {
                f"{pedal}.{knob}": value
                for (pedal, knob, _), value in zip(axes, combo, strict=True)
            }
            frames.append(self._frame(index, bound_steps, assignment))
        return frames

    def _frame(
        self,
        index: int,
        bound_steps: list[tuple[Pedal, dict[str, Any]]],
        assignment: dict[str, Any],
    ) -> Frame:
        values: dict[str, dict[str, Any]] = {}
        for pedal, bound in bound_steps:
            resolved: dict[str, Any] = {}
            for name, raw in bound.items():
                key = f"{pedal.name}.{name}"
                resolved[name] = assignment[key] if key in assignment else raw
            values[pedal.name] = pedal.coerce(resolved)
        # Re-read the axis values post-coercion so labels match emitted values.
        axes = {
            key: values[key.split(".", 1)[0]][key.split(".", 1)[1]]
            for key in assignment
        }
        return Frame(index=index, values=values, axes=axes)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "chain": self.render_chain(),
        }
        if self.doc:
            out["doc"] = self.doc
        if self.max_frames != DEFAULT_MAX_FRAMES:
            out["max_frames"] = self.max_frames
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Board:
        if "chain" not in data:
            raise BoardError(f"board {data.get('name', '?')!r} has no 'chain'")
        return cls.from_chain(
            name=data.get("name", "board"),
            chain=data["chain"],
            doc=data.get("doc", ""),
            max_frames=int(data.get("max_frames", DEFAULT_MAX_FRAMES)),
        )
