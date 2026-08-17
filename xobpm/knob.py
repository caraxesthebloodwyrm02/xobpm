"""Knobs: the atom of the control surface.

A Knob is one typed, ranged, named parameter. It is deliberately serializable —
``kind`` is a string rather than a ``type`` object — because boards are stored as
TOML and plans are emitted as JSONL, and a ``type`` survives neither.

Range policy: :meth:`Knob.coerce` is strict. A value outside ``[lo, hi]`` raises
rather than silently clamping, so a config typo of ``1270`` for ``127`` surfaces
instead of being absorbed. Callers that genuinely want knob-stop behaviour (sweep
endpoints, harvested defaults) ask for it explicitly via :meth:`Knob.clamp`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

KnobKind = Literal["float", "int", "str", "bool"]

KNOB_KINDS: Final[frozenset[str]] = frozenset({"float", "int", "str", "bool"})

# Accepted spellings for bool knobs. Mirrors the idiom already used by
# mangrove's debug gate (MANGROVE_APPARAT_DEBUG in {1,true,yes,on}) so a
# harvested env knob round-trips through xobpm unchanged.
_TRUE: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSE: Final[frozenset[str]] = frozenset({"0", "false", "no", "off", ""})


class KnobError(ValueError):
    """Base class for every knob-level failure."""


class KnobTypeError(KnobError):
    """A value could not be cast to the knob's kind."""


class KnobRangeError(KnobError):
    """A value cast cleanly but fell outside the knob's declared range."""


@dataclass(frozen=True, slots=True)
class Knob:
    """One named, typed, ranged parameter.

    Args:
        name: Knob identifier, unique within its pedal.
        kind: One of ``float``, ``int``, ``str``, ``bool``.
        lo: Inclusive lower bound. Numeric kinds only; ``None`` means unbounded.
        hi: Inclusive upper bound. Numeric kinds only; ``None`` means unbounded.
        default: Value used when a board does not set this knob.
        unit: Free-form display unit ("s", "Hz", "0..127"). Never parsed.
        doc: One-line description, carried through to ``xobpm describe``.
    """

    name: str
    kind: KnobKind = "float"
    lo: float | None = None
    hi: float | None = None
    default: Any = None
    unit: str = ""
    doc: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise KnobError("knob name must be non-empty")
        if self.kind not in KNOB_KINDS:
            raise KnobError(f"knob {self.name!r}: unknown kind {self.kind!r} (want one of {sorted(KNOB_KINDS)})")
        if self.kind in {"str", "bool"} and (self.lo is not None or self.hi is not None):
            raise KnobError(f"knob {self.name!r}: kind {self.kind!r} cannot carry a numeric range")
        if self.lo is not None and self.hi is not None and self.lo > self.hi:
            raise KnobError(f"knob {self.name!r}: lo {self.lo} exceeds hi {self.hi}")

    @property
    def is_numeric(self) -> bool:
        return self.kind in {"float", "int"}

    def cast(self, raw: Any) -> Any:
        """Cast ``raw`` to this knob's kind without applying the range check."""
        match self.kind:
            case "float":
                return self._cast_number(raw, float)
            case "int":
                return self._cast_number(raw, int)
            case "bool":
                return self._cast_bool(raw)
            case _:
                return str(raw)

    def _cast_number(self, raw: Any, ctor: type) -> Any:
        if isinstance(raw, bool):
            # bool is an int subclass; accepting it here would make `gain:true`
            # silently mean 1.0. Reject it rather than surprise the operator.
            raise KnobTypeError(f"knob {self.name!r}: expected {self.kind}, got bool {raw!r}")
        try:
            if ctor is int and isinstance(raw, str) and raw.strip() != raw:
                raw = raw.strip()
            return ctor(raw)
        except (TypeError, ValueError) as exc:
            raise KnobTypeError(f"knob {self.name!r}: cannot read {raw!r} as {self.kind}") from exc

    def _cast_bool(self, raw: Any) -> bool:
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)):
            return bool(raw)
        text = str(raw).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise KnobTypeError(
            f"knob {self.name!r}: cannot read {raw!r} as bool "
            f"(want one of {sorted(_TRUE | (_FALSE - {''}))})"
        )

    def coerce(self, raw: Any) -> Any:
        """Cast ``raw`` and enforce the declared range.

        Raises:
            KnobTypeError: the value is not of this knob's kind.
            KnobRangeError: the value is in range-carrying kind but out of bounds.
        """
        value = self.cast(raw)
        if not self.is_numeric:
            return value
        if self.lo is not None and value < self.lo:
            raise KnobRangeError(f"knob {self.name!r}: {value} below minimum {self.lo}")
        if self.hi is not None and value > self.hi:
            raise KnobRangeError(f"knob {self.name!r}: {value} above maximum {self.hi}")
        return value

    def clamp(self, raw: Any) -> Any:
        """Cast ``raw`` and pull it inside the range instead of raising.

        This is the knob-stop behaviour: turning past the stop leaves you at the
        stop. Used for sweep endpoints and harvested defaults, never for operator
        input — see the module docstring.
        """
        value = self.cast(raw)
        if not self.is_numeric:
            return value
        if self.lo is not None and value < self.lo:
            return self.lo if self.kind == "float" else int(self.lo)
        if self.hi is not None and value > self.hi:
            return self.hi if self.kind == "float" else int(self.hi)
        return value

    def resolved_default(self) -> Any:
        """The default, cast and range-checked; ``None`` stays ``None``."""
        if self.default is None:
            return None
        return self.coerce(self.default)

    def to_dict(self) -> dict[str, Any]:
        """Serializable form, used by ``describe`` and by plan emission."""
        out: dict[str, Any] = {"name": self.name, "kind": self.kind}
        if self.lo is not None:
            out["lo"] = self.lo
        if self.hi is not None:
            out["hi"] = self.hi
        if self.default is not None:
            out["default"] = self.default
        if self.unit:
            out["unit"] = self.unit
        if self.doc:
            out["doc"] = self.doc
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Knob:
        return cls(
            name=data["name"],
            kind=data.get("kind", "float"),
            lo=data.get("lo"),
            hi=data.get("hi"),
            default=data.get("default"),
            unit=data.get("unit", ""),
            doc=data.get("doc", ""),
        )

    def render(self) -> str:
        """One-line human form, e.g. ``master: int 0..127 = 127``."""
        span = ""
        if self.lo is not None or self.hi is not None:
            span = f" {'' if self.lo is None else self.lo}..{'' if self.hi is None else self.hi}"
        if self.default is None:
            default = ""
        elif self.default == "":
            default = ' = ""'
        else:
            default = f" = {self.default}"
        unit = f" [{self.unit}]" if self.unit else ""
        return f"{self.name}: {self.kind}{span}{default}{unit}"
