#!/usr/bin/env python3
"""Disclose whether a skill sits upstream or downstream of the execution seam.

The skill layer is **not flat**. Each skill declares, in its own text, where it
sits relative to the moment execution begins — and that ordering is a constraint
on composition, not a preference. Two skills that both claim Stage 1 cannot
compose; a mapping skill placed after execution has nothing left to map.

This script does not decide the ordering. It reads what each skill says about
itself and reports the binding, so extending a function "in that proximity"
starts from a disclosed direction rather than an assumed one.

Conventions (workspace ``system/probes/`` contract):
  * One JSON record per invocation on stdout when ``--json`` is passed.
  * Anything not determinable is reported in ``unmeasured`` WITH A REASON.
  * Deterministic. No network. No writes.

Exit: 0 all bindings determined | 2 bad input | 3 something undetermined.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

DEFAULT_SKILL_ROOT: Final[Path] = Path.home() / ".claude" / "skills"

# Phrases that place a skill relative to the execution seam. Each pattern is
# paired with the direction it implies. These are read from the skill's own
# prose — the script never assigns a direction a skill did not claim.
_UPSTREAM: Final[tuple[tuple[str, str], ...]] = (
    (r"before any code runs", "declares it runs before code"),
    (r"before any execution begins", "declares it runs before execution"),
    (r"before reasoning begins", "declares it runs before reasoning"),
    (r"map before we reason", "declares mapping precedes reasoning"),
    (r"no code written", "declares it writes no code"),
    (r"mapping only", "declares itself mapping-only"),
    (r"pre-execution", "declares itself pre-execution"),
    (r"handed to gated-execution", "hands a package to the executor"),
)

_DOWNSTREAM: Final[tuple[tuple[str, str], ...]] = (
    (r"after /?gated-execution stage 6", "declares entry after executor Stage 6"),
    (r"before sharing plans", "declares it dresses output for sharing"),
    (r"downstream tools", "declares it feeds downstream indexers"),
    (r"ensures those outputs are dressed", "declares it post-processes output"),
)

_EXECUTOR: Final[tuple[tuple[str, str], ...]] = (
    (r"use after you know what to do but before doing it", "declares itself the seam"),
    (r"stage 6", "terminates at a reporting stage"),
)


@dataclass
class Binding:
    """One skill's declared position relative to the execution seam."""

    name: str
    direction: str = "undetermined"
    evidence: list[str] = field(default_factory=list)
    stages: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill": self.name,
            "direction": self.direction,
            "stages": self.stages,
            "evidence": self.evidence,
        }


def classify(name: str, text: str) -> Binding:
    """Read a skill's own text for its declared position.

    A skill matching signals on both sides is reported as ``both`` rather than
    being forced to one — an ambiguous declaration is a finding about the skill,
    not something for this script to resolve.
    """
    low = text.lower()
    b = Binding(name=name)
    b.stages = len(set(re.findall(r"^#{2,3}\s*stage\s+(\d+)", low, re.M)))

    up = [why for pat, why in _UPSTREAM if re.search(pat, low)]
    down = [why for pat, why in _DOWNSTREAM if re.search(pat, low)]
    seam = [why for pat, why in _EXECUTOR if re.search(pat, low)]

    if up and not down:
        b.direction = "upstream"
    elif down and not up:
        b.direction = "downstream"
    elif up and down:
        b.direction = "both"
    elif seam:
        b.direction = "seam"

    b.evidence = [*(f"upstream: {w}" for w in up),
                  *(f"downstream: {w}" for w in down),
                  *(f"seam: {w}" for w in seam)]
    return b


def collect(root: Path, names: list[str]) -> tuple[list[Binding], list[str]]:
    bindings: list[Binding] = []
    unmeasured: list[str] = []
    for name in names:
        path = root / name / "SKILL.md"
        if not path.is_file():
            unmeasured.append(f"{name}: no SKILL.md at {path}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            unmeasured.append(f"{name}: cannot read {path}: {exc}")
            continue
        b = classify(name, text)
        if b.direction == "undetermined":
            unmeasured.append(
                f"{name}: no positional claim found in its own text; "
                "direction cannot be assigned without the skill declaring one"
            )
        bindings.append(b)
    return bindings, unmeasured


def render(bindings: list[Binding], unmeasured: list[str]) -> str:
    order = {"upstream": 0, "seam": 1, "both": 1, "downstream": 2, "undetermined": 3}
    rows = sorted(bindings, key=lambda b: (order.get(b.direction, 9), b.name))
    out = ["", "  skill layer — declared binding relative to the execution seam", ""]
    for b in rows:
        arrow = {
            "upstream": "──▶ ", "seam": "  ◆ ", "downstream": " ◀──",
            "both": " ◀▶ ", "undetermined": "  ? ",
        }[b.direction]
        stage = f"{b.stages} stages" if b.stages else "stages undeclared"
        out.append(f"  {arrow} {b.name:<18} {b.direction:<13} {stage}")
        for e in b.evidence:
            out.append(f"          └─ {e}")
    if unmeasured:
        out += ["", "  unmeasured:"] + [f"    - {u}" for u in unmeasured]
    out += [
        "",
        "  Reading: upstream skills produce what the seam consumes; downstream",
        "  skills consume what it produced. Extending a function in this",
        "  proximity means matching the side it is declared on — a mapping step",
        "  placed after execution has nothing left to map.",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="skill_binding.py", description=__doc__)
    ap.add_argument("skills", nargs="*",
                    default=["start-group", "start-sampling", "gated-execution", "WARDROBE"])
    ap.add_argument("--root", default=str(DEFAULT_SKILL_ROOT))
    ap.add_argument("--json", action="store_true", help="emit one JSON record")
    args = ap.parse_args(argv)

    root = Path(args.root).expanduser()
    if not root.is_dir():
        print(json.dumps({"probe": "skill_binding",
                          "error": f"skill root is not a directory: {root}"}))
        return 2

    bindings, unmeasured = collect(root, args.skills)
    if args.json:
        json.dump(
            {
                "probe": "skill_binding",
                "dimension": 1,
                "bindings": [b.to_dict() for b in bindings],
                "unmeasured": unmeasured,
            },
            sys.stdout, indent=2,
        )
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render(bindings, unmeasured))
    return 3 if unmeasured else 0


if __name__ == "__main__":
    sys.exit(main())
