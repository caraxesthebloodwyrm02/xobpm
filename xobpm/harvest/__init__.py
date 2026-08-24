"""Harvest: build racks from catalogs that already exist.

xobpm does not ask you to re-describe your codebase. Two of the three packages
in this workspace already publish a machine-readable parameter catalog, and the
third publishes its knobs as documented environment variables:

* ``galvastron control-json`` emits ``configuration[]`` (env settings with
  defaults and effects) and ``surfaces[].commands[]`` (each carrying an explicit
  ``mutation`` boolean).
* mangrove's ``PHASE_REGISTRY`` stores ``(handler, signature, param_map)`` —
  which is exactly *(pedal, knob types, knob order)*.
* ``tron-health`` gates its probes with a five-knob EQ.

Each adapter returns a :class:`~xobpm.pedal.Rack`. ``xobpm scan`` merges them
under a prefix so two catalogs cannot silently shadow each other.
"""

from __future__ import annotations

import re
from typing import Final, Literal

_SLUG_ILLEGAL: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9_]+")


class HarvestError(RuntimeError):
    """A catalog could not be read or understood."""


def slug(text: str) -> str:
    """Reduce arbitrary catalog text to a chain-DSL-legal identifier.

    ``"galvastron:metrics-json"`` -> ``"galvastron_metrics_json"``
    ``"respond --phase germinate"`` -> ``"respond_phase_germinate"``
    """
    out = _SLUG_ILLEGAL.sub("_", text.strip()).strip("_")
    out = re.sub(r"_{2,}", "_", out)
    if not out:
        raise HarvestError(f"cannot derive an identifier from {text!r}")
    if out[0].isdigit():
        out = f"_{out}"
    return out


def infer_kind(default: str | None) -> Literal["float", "int", "str", "bool"]:
    """Guess a knob kind from a catalog's string default.

    Env catalogs are all-strings, but treating ``TRON_DISPATCH_DEPTH="0"`` as a
    string would forbid sweeping it numerically. So: parses as int -> ``int``,
    else parses as float -> ``float``, else ``str``. Conservative in the sense
    that it never widens a value's meaning, only its arithmetic.
    """
    if default is None or default == "":
        return "str"
    text = str(default).strip()
    if _parses_as(text, int):
        return "int"
    if _parses_as(text, float):
        return "float"
    return "str"


def _parses_as(text: str, ctor: type) -> bool:
    try:
        ctor(text)
    except (TypeError, ValueError):
        return False
    return True


from .automation import harvest_automation  # noqa: E402
from .galvastron import harvest_galvastron  # noqa: E402
from .mangrove import harvest_mangrove  # noqa: E402
from .tronhealth import harvest_tron_health  # noqa: E402

ADAPTERS = {
    "automation": harvest_automation,
    "dsp": harvest_automation,
    "galvastron": harvest_galvastron,
    "mangrove": harvest_mangrove,
    "tron-health": harvest_tron_health,
}

__all__ = [
    "ADAPTERS",
    "HarvestError",
    "harvest_automation",
    "harvest_galvastron",
    "harvest_mangrove",
    "harvest_tron_health",
    "infer_kind",
    "slug",
]
