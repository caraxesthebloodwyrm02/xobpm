"""xobpm.customclass — CustomClass and MythosClass Architecture Abstractions.

Provides high-level narrative, epistemic, and mythic grounding wrappers around
xobpm typed Knobs, Pedals, and multi-axis parameter Boards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from xobpm.argv_semantic_index import ArgvSemanticIndexer
from xobpm.knob import Knob
from xobpm.pedal import Pedal


@dataclass(frozen=True, slots=True)
class CustomClass:
    """Base class for domain-specific custom parameter abstractions."""

    name: str
    domain: str
    attributes: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_argv(
        cls, name: str, domain: str, argv_line: str, indexer: ArgvSemanticIndexer | None = None
    ) -> CustomClass:
        """Constructs an instance dynamically populated by semantic argv parsing."""
        idx = indexer or ArgvSemanticIndexer()
        result = idx._refine_single_argv_line(argv_line)

        attrs = dict(result["named_kwargs"])
        for i, val in enumerate(result.get("positional_args", [])):
            attrs[f"pos_{i}"] = val

        return cls(name=name, domain=domain, attributes=attrs)


@dataclass(frozen=True, slots=True)
class MythosClass(CustomClass):
    """Mythic / Epistemic Grounding Class.

    Binds structural audio engineering, harmonic geometries, and quantum/cosmological
    metaphors to concrete, executable xobpm Pedals and Knobs.
    """

    archetype: str = "ResonantHarness"
    harmonic_order: int = 12  # 12-TET / Circle of Fifths / 4x4=12 Bounce
    invariants: tuple[str, ...] = (
        "fail_closed_mutation",
        "order_independent_resolution",
        "continuous_curvature",
        "sub_anchor_monolithic_bass",
    )

    @classmethod
    def from_argv(
        cls, name: str, domain: str, argv_line: str, indexer: ArgvSemanticIndexer | None = None
    ) -> MythosClass:
        """Constructs a MythosClass with semantic mapping for archetype and harmonic_order."""
        idx = indexer or ArgvSemanticIndexer()
        result = idx._refine_single_argv_line(argv_line)

        attrs = dict(result["named_kwargs"])
        archetype = attrs.pop("archetype", "ResonantHarness")
        try:
            harmonic_order = int(attrs.pop("harmonic_order", 12))
        except ValueError:
            harmonic_order = 12

        for i, val in enumerate(result.get("positional_args", [])):
            attrs[f"pos_{i}"] = val

        return cls(
            name=name,
            domain=domain,
            archetype=str(archetype),
            harmonic_order=harmonic_order,
            attributes=attrs,
        )

    def to_pedal(self) -> Pedal:
        """Translates this Mythos instance into an active xobpm Pedal.

        Note:
            Unbound. ``Pedal.effective_mutates`` therefore returns ``True`` —
            the fail-closed verdict for unwired pedals. The pedal also fails
            the ``is_executable`` gate, so this is descriptive only; no mythos
            pedal will ever be invoked by ``run_frames``.
        """
        return Pedal(
            name=f"mythos_{self.name.lower()}",
            doc=f"Mythos entity [{self.name}] bound to archetype {self.archetype}",
            knobs=(
                Knob("resonance", kind="float", lo=0.0, hi=1.0, default=0.707, unit="ratio", doc="Epistemic resonance factor"),
                Knob("harmonic_depth", kind="int", lo=1, hi=self.harmonic_order, default=7, unit="order", doc="Active modal depth"),
                Knob("entropy_gate", kind="float", lo=0.0, hi=100.0, default=0.0, unit="dB", doc="Uncertainty damping floor"),
            ),
        )

    def render_spec(self) -> dict[str, Any]:
        """Serializes the mythos definition to structured metadata."""
        return {
            "name": self.name,
            "domain": self.domain,
            "archetype": self.archetype,
            "harmonic_order": self.harmonic_order,
            "invariants": list(self.invariants),
            "attributes": self.attributes,
        }
