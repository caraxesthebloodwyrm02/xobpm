"""Pedals and the rack that holds them.

A :class:`Pedal` is a named unit: an ordered list of knobs plus the binding that
says what those knobs drive. A :class:`Rack` is the collection of pedals
available to a board — hand-declared in TOML, or harvested from a live catalog
by :mod:`xobpm.harvest`.

Knob order is load-bearing. It is what lets ``clamp:0.0,5.0`` mean
``{min_val: 0.0, max_val: 5.0}`` — the same positional-to-named mapping mangrove
performs with its ``param_map``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .binding import Binding, binding_from_dict
from .chain import Step
from .knob import Knob


class PedalError(ValueError):
    """A pedal could not be built, or a step could not be bound to it."""


@dataclass(frozen=True, slots=True)
class Pedal:
    """A named unit of knobs wired to something real.

    Args:
        name: Pedal identifier, unique within a rack. Addressed by the chain DSL.
        knobs: Ordered knobs. Order defines positional argument mapping.
        binding: What firing this pedal actually drives.
        doc: One-line description.
        mutates: Whether firing changes state. ``None`` defers to the binding's
            conservative default, which is ``True`` wherever the answer is not
            provably no.
        source: Provenance — ``"hand"``, or the catalog it was harvested from.
    """

    name: str
    knobs: tuple[Knob, ...] = ()
    binding: Binding | None = None
    doc: str = ""
    mutates: bool | None = None
    source: str = "hand"

    def __post_init__(self) -> None:
        if not self.name:
            raise PedalError("pedal name must be non-empty")
        seen: set[str] = set()
        for knob in self.knobs:
            if knob.name in seen:
                raise PedalError(f"pedal {self.name!r}: duplicate knob {knob.name!r}")
            seen.add(knob.name)

    @property
    def knob_names(self) -> tuple[str, ...]:
        return tuple(knob.name for knob in self.knobs)

    @property
    def effective_mutates(self) -> bool:
        """Whether firing this pedal changes state. Fails closed."""
        if self.mutates is not None:
            return self.mutates
        if self.binding is None:
            return True
        return self.binding.default_mutates

    def knob(self, name: str) -> Knob:
        for knob in self.knobs:
            if knob.name == name:
                return knob
        raise PedalError(
            f"pedal {self.name!r} has no knob {name!r} (has: {', '.join(self.knob_names) or 'none'})"
        )

    def bind(self, step: Step) -> dict[str, Any]:
        """Map a step's arguments onto knob names, filling defaults.

        Values are returned as written — a swept knob stays a
        :class:`~xobpm.sweep.Sweep` here and is expanded by the board. Casting
        happens later, in :meth:`coerce`, once values are scalar.
        """
        if step.pedal != self.name:
            raise PedalError(f"step addresses {step.pedal!r}, not {self.name!r}")

        if len(step.positional) > len(self.knobs):
            raise PedalError(
                f"pedal {self.name!r} takes {len(self.knobs)} positional knob(s) "
                f"({', '.join(self.knob_names) or 'none'}), got {len(step.positional)}"
            )

        values: dict[str, Any] = {}
        for index, value in enumerate(step.positional):
            values[self.knobs[index].name] = value

        for name, value in step.named.items():
            self.knob(name)  # raises with a helpful message if unknown
            if name in values:
                raise PedalError(
                    f"pedal {self.name!r}: knob {name!r} set both positionally and by name"
                )
            values[name] = value

        for knob in self.knobs:
            if knob.name not in values and knob.default is not None:
                values[knob.name] = knob.default

        return values

    def coerce(self, values: dict[str, Any]) -> dict[str, Any]:
        """Cast and range-check a fully scalar value mapping."""
        return {name: self.knob(name).coerce(raw) for name, raw in values.items()}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "knobs": [knob.to_dict() for knob in self.knobs],
        }
        if self.binding is not None:
            out["binding"] = self.binding.to_dict()
        if self.doc:
            out["doc"] = self.doc
        if self.mutates is not None:
            out["mutates"] = self.mutates
        if self.source:
            out["source"] = self.source
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Pedal:
        binding_data = data.get("binding")
        return cls(
            name=data["name"],
            knobs=tuple(Knob.from_dict(k) for k in data.get("knobs", ())),
            binding=binding_from_dict(binding_data) if binding_data else None,
            doc=data.get("doc", ""),
            mutates=data.get("mutates"),
            source=data.get("source", "hand"),
        )

    def render(self) -> str:
        """Multi-line human form for ``xobpm describe``."""
        flag = "mutates" if self.effective_mutates else "read-only"
        kind = self.binding.kind if self.binding else "unbound"
        head = f"{self.name}  [{kind}, {flag}]"
        if self.doc:
            head += f"\n  {self.doc}"
        for knob in self.knobs:
            head += f"\n    {knob.render()}"
        return head


@dataclass(frozen=True, slots=True)
class BoundStep:
    """A step bound to a specific pedal with mapped and validated named arguments."""

    pedal: Pedal
    step: Step
    named_args: dict[str, Any]


@dataclass
class Rack:
    """A named collection of pedals, addressable by name."""

    pedals: dict[str, Pedal] = field(default_factory=dict)

    def __contains__(self, name: str) -> bool:
        return name in self.pedals

    def __getitem__(self, name: str) -> Pedal:
        return self.get(name)

    def __len__(self) -> int:
        return len(self.pedals)

    def __iter__(self):
        return iter(self.pedals.values())

    def bind_chain(self, chain: list[Step] | tuple[Step, ...]) -> list[BoundStep]:
        """Bind a sequence of steps to their matching pedals in this rack."""
        bound: list[BoundStep] = []
        for step in chain:
            pedal = self.get(step.pedal)
            named_args = pedal.bind(step)
            bound.append(BoundStep(pedal=pedal, step=step, named_args=named_args))
        return bound

    def add(self, pedal: Pedal) -> None:
        if pedal.name in self.pedals:
            raise PedalError(f"rack already holds a pedal named {pedal.name!r}")
        self.pedals[pedal.name] = pedal

    def merge(self, other: Rack, *, prefix: str = "") -> None:
        """Fold another rack in, optionally namespacing its pedals.

        Harvested racks from different catalogs collide readily — galvastron and
        mangrove both expose a ``stats``-ish surface — so ``scan`` prefixes by
        default rather than letting one silently shadow the other.
        """
        for name, pedal in other.pedals.items():
            new_name = f"{prefix}{name}" if prefix else name
            if new_name in self.pedals:
                raise PedalError(
                    f"merge collision on {new_name!r}; pass a distinct prefix to disambiguate"
                )
            self.pedals[new_name] = (
                pedal if new_name == pedal.name else _renamed(pedal, new_name)
            )

    def get(self, name: str) -> Pedal:
        if name not in self.pedals:
            near = [p for p in sorted(self.pedals) if p.startswith(name[:3])][:5]
            hint = f" (did you mean: {', '.join(near)}?)" if near else ""
            raise PedalError(f"no pedal named {name!r} in rack{hint}")
        return self.pedals[name]

    def names(self) -> list[str]:
        return sorted(self.pedals)

    def to_dict(self) -> dict[str, Any]:
        return {"pedals": [p.to_dict() for p in self.pedals.values()]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rack:
        rack = cls()
        for entry in data.get("pedals", ()):
            rack.add(Pedal.from_dict(entry))
        return rack


def _renamed(pedal: Pedal, name: str) -> Pedal:
    return Pedal(
        name=name,
        knobs=pedal.knobs,
        binding=pedal.binding,
        doc=pedal.doc,
        mutates=pedal.mutates,
        source=pedal.source,
    )
