"""Harvest tron-health's EQ.

``tron-health`` already *is* a pedal. It gates which probes execute through a
three-band EQ with a master and a threshold, all 0..127, and the gate is a
mixing-desk formula::

    (band_gain * master) / 127 >= threshold

xobpm does not reimplement that. It harvests the five knobs as an env pedal, and
pairs them with an argv pedal that runs the binary — so a board like::

    eq:master=0~127@8/tron_health

sets the EQ and runs the probe eight times across the master's range. That is
the whole point of the package in one line.

Band membership is recorded **as measured**, not as documented. Bands are
assigned by registration index, not by name: indices 0-2 are low, 3 is mid, 4 is
high, and 5 and beyond fall to mid. The package docs describe five probes; there
are six, and the sixth (``sites``) lands in mid.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

from ..binding import ArgvBinding, EnvBinding
from ..knob import Knob
from ..paths import galvastron_root, subprocess_env
from ..pedal import Pedal, Rack

# Defaults read from cmd/tron-health/eq.go. Note HI is 96, not the 0 that file's
# own header comment claims — the code is the authority.
EQ_DEFAULTS: Final[dict[str, int]] = {
    "lo": 127,
    "mid": 127,
    "hi": 96,
    "master": 127,
    "threshold": 64,
}

EQ_VARS: Final[dict[str, str]] = {
    "lo": "TRON_HEALTH_LO_BAND",
    "mid": "TRON_HEALTH_MID_BAND",
    "hi": "TRON_HEALTH_HI_BAND",
    "master": "TRON_HEALTH_MASTER",
    "threshold": "TRON_HEALTH_THRESHOLD",
    "skip": "TRON_HEALTH_SKIP_PROBES",
}

# Fallback if the binary is not built. Measured 2026-08-16 from --list-probes.
FALLBACK_PROBES: Final[tuple[str, ...]] = (
    "registry",
    "identity",
    "engine",
    "physics_constants",
    "drift",
    "sites",
)


def band_for_index(index: int) -> str:
    """Which EQ band a probe lands in, given its registration index."""
    if index <= 2:
        return "lo"
    if index == 3:
        return "mid"
    if index == 4:
        return "hi"
    return "mid"


def list_probes(root: Path | None = None, *, timeout: int = 30) -> tuple[str, ...]:
    """Ask the binary for its probes; fall back to the measured list."""
    root = root or galvastron_root()
    binary = root / "bin" / "tron-health"
    if not binary.exists():
        return FALLBACK_PROBES
    try:
        completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            [str(binary), "--list-probes"],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=root,
            env=subprocess_env(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return FALLBACK_PROBES
    names = tuple(line.strip() for line in completed.stdout.splitlines() if line.strip())
    return names or FALLBACK_PROBES


def _band_doc(probes: tuple[str, ...]) -> dict[str, str]:
    """Group probe names by the band their registration index puts them in."""
    grouped: dict[str, list[str]] = {"lo": [], "mid": [], "hi": []}
    for index, name in enumerate(probes):
        grouped[band_for_index(index)].append(name)
    return {band: ", ".join(names) or "none" for band, names in grouped.items()}


def harvest_tron_health(
    root: Path | None = None,
    *,
    probes: tuple[str, ...] | None = None,
) -> Rack:
    """Build a rack holding the EQ pedal and the probe runner."""
    root = root or galvastron_root()
    probes = probes if probes is not None else list_probes(root)
    bands = _band_doc(probes)

    eq_knobs = [
        Knob(
            name=band,
            kind="int",
            lo=0,
            hi=127,
            default=EQ_DEFAULTS[band],
            unit="0..127",
            doc=f"gain for the {band} band ({bands[band]})",
        )
        for band in ("lo", "mid", "hi")
    ]
    eq_knobs.append(
        Knob(
            name="master",
            kind="int",
            lo=0,
            hi=127,
            default=EQ_DEFAULTS["master"],
            unit="0..127",
            doc="master gain; a probe runs when band*master/127 >= threshold",
        )
    )
    eq_knobs.append(
        Knob(
            name="threshold",
            kind="int",
            lo=0,
            hi=127,
            default=EQ_DEFAULTS["threshold"],
            unit="0..127",
            doc="probes gating below this level do not execute",
        )
    )
    eq_knobs.append(
        Knob(
            name="skip",
            kind="str",
            default="",
            doc=f"comma-separated probes to skip; one of {', '.join(probes)}",
        )
    )

    rack = Rack()
    rack.add(
        Pedal(
            name="eq",
            knobs=tuple(eq_knobs),
            binding=EnvBinding(keys=dict(EQ_VARS)),
            doc="tron-health three-band probe EQ",
            mutates=False,
            source="tron-health:eq.go",
        )
    )
    rack.add(
        Pedal(
            name="tron_health",
            knobs=(),
            binding=ArgvBinding(
                argv=("bin/tron-health", "--json"),
                cwd=str(root),
                mutates=False,
            ),
            doc="run every gated probe and report JSON (read-only; loads no policy, needs no operator)",
            mutates=False,
            source="tron-health:main.go",
        )
    )
    rack.add(
        Pedal(
            name="tron_health_probe",
            knobs=(
                Knob(
                    name="probe",
                    kind="str",
                    default=probes[0] if probes else "registry",
                    doc=f"single probe to run; one of {', '.join(probes)}",
                ),
            ),
            binding=ArgvBinding(
                argv=("bin/tron-health", "--json", "--probe", "{probe}"),
                cwd=str(root),
                mutates=False,
            ),
            doc="run one named probe",
            mutates=False,
            source="tron-health:main.go",
        )
    )
    return rack
