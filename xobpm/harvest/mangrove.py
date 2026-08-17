"""Harvest mangrove's phase-handler registry.

``PHASE_REGISTRY`` maps a phase name to ``(handler, signature, param_map)``.
That is already a pedal in all but name: ``param_map`` gives knob *order*,
``signature`` gives knob *type*. The mapping is mechanical.

Harvest runs mangrove's own interpreter in a subprocess rather than importing
mangrove in-process. Two reasons, both measured: mangrove's ``pyproject.toml``
puts ``mangrove_platform/`` on ``sys.path``, so an in-process ``import mcp``
resolves to mangrove's local package rather than the installed distribution; and
mangrove's venv is a different environment from xobpm's.

Two registry facts are encoded here:

* Six phases are registered from ``apparat/__init__.py`` with ``signature=None``,
  which bypasses parameter validation entirely. They are harvested as zero-knob
  pedals, which is the honest reading — xobpm will not invent knobs the registry
  does not declare.
* ``compliance_baseline`` writes LICENSE, NOTICE and TERMS_OF_ENGAGEMENT.md to
  disk. It is hard-marked mutating regardless of what else is inferred, so it can
  never be executed by a read-only run.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Final

from ..binding import PhraseBinding
from ..knob import KNOB_KINDS, Knob
from ..paths import mangrove_python, mangrove_root
from ..pedal import Pedal, Rack

# Phases that change state outside the grid. Everything else in the registry is
# a pure list[GridCell] transform.
KNOWN_MUTATING: Final[frozenset[str]] = frozenset({"compliance_baseline"})

# Dumps the registry as JSON. Imports the package (not just the module) so that
# apparat/__init__.py runs and registers its six phases.
_DUMP_PROGRAM: Final[str] = """
import json
import mangrove_platform.apparat  # noqa: F401 - runs the package registrations
from mangrove_platform.apparat.apparat import PHASE_REGISTRY

out = []
for name, (handler, signature, param_map) in sorted(PHASE_REGISTRY.items()):
    doc = (handler.__doc__ or "").strip().splitlines()
    out.append({
        "name": name,
        "signature": (
            None if signature is None
            else {k: getattr(v, "__name__", str(v)) for k, v in signature.items()}
        ),
        "param_map": list(param_map) if param_map else [],
        "module": getattr(handler, "__module__", ""),
        "handler": getattr(handler, "__name__", ""),
        "doc": doc[0] if doc else "",
    })
print(json.dumps(out))
"""


def _harvest_error(message: str) -> RuntimeError:
    from . import HarvestError

    return HarvestError(message)


def read_registry(
    root: Path | None = None,
    *,
    python: Path | None = None,
    timeout: int = 60,
) -> list[dict[str, Any]]:
    """Run mangrove's interpreter and return the dumped registry."""
    root = root or mangrove_root()
    python = python or mangrove_python()
    if not python.exists():
        raise _harvest_error(
            f"{python} not found. Run `uv sync --group dev` in {root} first."
        )

    env = dict(os.environ)
    # The shell may have an unrelated venv active; mangrove's own interpreter is
    # invoked directly, so an inherited VIRTUAL_ENV would only confuse tooling.
    env.pop("VIRTUAL_ENV", None)

    try:
        completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            [str(python), "-c", _DUMP_PROGRAM],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=root,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _harvest_error(f"could not run {python}: {exc}") from exc

    if completed.returncode != 0:
        tail = completed.stderr.strip().splitlines()[-4:]
        raise _harvest_error(
            f"registry dump failed (exit {completed.returncode}): {' / '.join(tail)}"
        )

    try:
        data = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise _harvest_error(
            f"registry dump did not return JSON: {completed.stdout.strip()[:200]!r}"
        ) from exc

    if not isinstance(data, list):
        raise _harvest_error(f"registry dump returned {type(data).__name__}, want list")
    return data


def _knobs_for(entry: dict[str, Any]) -> tuple[Knob, ...]:
    """Build knobs from a registry entry's signature and param_map.

    ``param_map`` is authoritative for order. Any signature key it omits is
    appended afterwards in sorted order so nothing is silently dropped.
    """
    signature = entry.get("signature")
    if not signature:
        # Covers both signature=None (validation bypassed) and signature={}
        # (no parameters accepted). Neither declares a knob.
        return ()

    order: list[str] = [name for name in entry.get("param_map") or [] if name in signature]
    order += sorted(name for name in signature if name not in order)

    knobs: list[Knob] = []
    for name in order:
        type_name = str(signature[name])
        kind = type_name if type_name in KNOB_KINDS else "str"
        knobs.append(
            Knob(
                name=name,
                kind=kind,
                doc=f"{entry['name']} parameter ({type_name})",
            )
        )
    return tuple(knobs)


def harvest_mangrove(
    root: Path | None = None,
    *,
    entries: list[dict[str, Any]] | None = None,
    python: Path | None = None,
) -> Rack:
    """Build a rack from mangrove's phase registry.

    Args:
        root: Package root. Defaults to the workspace's mangrove.
        entries: Pre-read registry dump, for tests that use a fixture instead of
            the live interpreter.
    """
    root = root or mangrove_root()
    if entries is None:
        entries = read_registry(root, python=python)

    rack = Rack()
    for entry in entries:
        name = entry.get("name")
        if not name:
            continue
        mutates = name in KNOWN_MUTATING
        knobs = _knobs_for(entry)
        doc = entry.get("doc", "")
        if mutates:
            doc = f"{doc} (writes to disk; xobpm will never execute this)".strip()
        rack.add(
            Pedal(
                name=name,
                knobs=knobs,
                # A phase handler takes (processor, params) and needs a live
                # processor, so it is not callable from a plan. What mangrove's
                # dispatcher *does* accept directly is its own phase syntax, so
                # that is what the pedal renders.
                binding=PhraseBinding(
                    template=phrase_template(name, knobs), dialect="mangrove.phase"
                ),
                doc=doc,
                mutates=mutates,
                source="mangrove:PHASE_REGISTRY",
            )
        )
    return rack


def phrase_template(name: str, knobs: tuple[Knob, ...]) -> str:
    """Build mangrove's own step syntax for a phase.

    ``scale`` with knob ``factor``      -> ``scale:{factor}``
    ``clamp`` with min_val, max_val     -> ``clamp:{min_val},{max_val}``
    ``initiate`` with no knobs          -> ``initiate``

    Knob order is param_map order, which is exactly the order mangrove's
    dispatcher maps positional arguments back onto.
    """
    if not knobs:
        return name
    return f"{name}:" + ",".join(f"{{{knob.name}}}" for knob in knobs)
