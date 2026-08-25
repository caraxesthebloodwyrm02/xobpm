"""The measurement instrument: one record, three dimensions, any medium.

``scripts/theme_probe.py`` proved the contract against CSS. This module lifts it
into the package and generalises the *target* while preserving the contract
verbatim, so a photograph, a WAV, and a Python module are all measurable in the
same units.

The three dimensions are fixed and do not grow:

* **X — length** (1D): counts. Bytes, lines, chars, longest line. The dimension
  that answers "does this frontmatter fit in 1024 characters".
* **Y — range** (2D): proximity. Which elements sit near which, on a plane.
  The dimension that answers "are these two the same composition twice".
* **Z — depth** (3D): transitive reach. Hop-by-hop until the frontier goes
  quiet. The dimension that answers "what breaks if I change this".

Conventions (workspace ``system/probes/`` contract, copied verbatim):

* One :class:`Record` per invocation, serialising to one JSON object.
* Anything not measurable goes in ``unmeasured`` **with a reason** — never
  guessed, never silently omitted.
* Deterministic. No network. No writes.

The reason for the ``unmeasured`` discipline is worked out in the catalogue: a
bits-per-pixel reading without a medium classification confidently misreports an
oil painting as the deepest image in the set. A probe that cannot determine
medium must say so rather than let a downstream lens infer depth from density.

Exit codes, for CLI callers: ``0`` measured clean, ``2`` bad input, ``3``
measured but something is unmeasured.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from .paths import WorkspaceError, is_inside_workspace

Dimension = Literal["length", "range", "depth"]

#: Exit codes. Named so callers do not repeat the integers.
EXIT_CLEAN: Final[int] = 0
EXIT_BAD_INPUT: Final[int] = 2
EXIT_UNMEASURED: Final[int] = 3

DIMENSION_AXIS: Final[dict[str, int]] = {"length": 1, "range": 2, "depth": 3}


class MeasureError(Exception):
    """A user-triggerable measurement failure.

    Becomes a clean JSON message, never a traceback — the same policy
    ``cli._USER_ERRORS`` applies to every other user-facing error in this
    package.
    """


@dataclass(slots=True)
class Record:
    """One measurement. The only thing a probe is allowed to emit.

    ``unmeasured`` is not an error list. It is the part of the answer the
    instrument could not reach, each entry carrying its own reason. A record
    with a populated ``unmeasured`` is still a valid measurement — it is an
    honest one.
    """

    probe: str
    dimension: int
    subject: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    items: list[dict[str, Any]] = field(default_factory=list)
    unmeasured: list[str] = field(default_factory=list)

    def note_unmeasured(self, what: str, reason: str) -> None:
        """Record something the instrument could not measure, and why.

        Both halves are required. ``what`` alone is a gap; ``what`` plus
        ``reason`` is a finding.
        """
        self.unmeasured.append(f"{what}: {reason}")

    @property
    def exit_code(self) -> int:
        return EXIT_UNMEASURED if self.unmeasured else EXIT_CLEAN

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"probe": self.probe, "dimension": self.dimension}
        if self.subject:
            out["subject"] = self.subject
        if self.values:
            out["values"] = self.values
        if self.items:
            out["items"] = self.items
        # Always emitted, even when empty: a consumer must be able to
        # distinguish "nothing unmeasured" from "this probe forgot to report".
        out["unmeasured"] = self.unmeasured
        return out

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=False)


def resolve_inside(raw: str | Path) -> Path:
    """Resolve a path and refuse anything outside the workspace.

    Mirrors :func:`xobpm.paths.is_inside_workspace`. A probe that reads a file
    named on the command line must not become a way to read arbitrary host
    files. The path is fully resolved before comparison, so ``..`` cannot
    escape.
    """
    try:
        candidate = Path(raw).expanduser().resolve()
    except (OSError, RuntimeError) as exc:  # RuntimeError: symlink loop
        raise MeasureError(f"cannot resolve path {str(raw)!r}: {exc}") from exc
    try:
        inside = is_inside_workspace(candidate)
    except WorkspaceError as exc:
        raise MeasureError(f"cannot locate the workspace: {exc}") from exc
    # The boundary check precedes the existence check deliberately: checking
    # existence first would answer "does this outside path exist" for any caller
    # who asks. A refusal that leaks the answer is not a refusal.
    if not inside:
        raise MeasureError(f"path is outside the workspace, refused: {str(raw)!r}")
    if not candidate.exists():
        raise MeasureError(f"no such file: {str(raw)!r}")
    return candidate
