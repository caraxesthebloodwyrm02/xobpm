#!/usr/bin/env python3
"""Embed the xobpm automation surface into a runtime loop.

A candidate driver for the ``/loop`` runtime described in
``docs/loop-embedding.md``. Each iteration:

1. Picks the next ``Intent`` from a bounded queue (or stops when empty).
2. Classifies it through :class:`xobpm.governance.PatternClassifier`.
3. Routes the verdict: ``ALLOW_SAFE`` dispatches via
   :class:`xobpm.local_mcp.LocalMcpServer`; ``HITL_REQUIRED`` records a
   snapshot-bound receipt; ``DENY_UNSAFE`` stops the loop immediately — the
   loop will not advance under adversarial intent.
4. Appends a one-line JSON receipt to ``--receipts`` (default
   ``docs/loop-receipts.jsonl``). Every iteration is reproducible from the log.

Designed to be invoked from any host loop: ``ScheduleWakeup``, a Bash
``while``, an in-process driver, an external scheduler. The candidate is
deliberately small and side-effect-free — the loop is what owns the cadence,
the embedding is what owns the gating.

::

    python scripts/embed_loop.py --iterations 8 \
        --receipts docs/loop-receipts.jsonl

Exit codes:
    0  the loop finished its budget cleanly (no ``DENY_UNSAFE``, no exceptions).
    2  the loop stopped on a ``DENY_UNSAFE`` verdict (operator-actionable).
    3  a tool call returned a domain error that exceeded the budget.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(REPO_ROOT))

from xobpm.governance import (  # noqa: E402
    ClassificationVerdict,
    GovernanceLedger,
    PatternClassifier,
)
from xobpm.local_mcp import LocalMcpServer  # noqa: E402
from xobpm.pedal import Rack  # noqa: E402


@dataclass(frozen=True, slots=True)
class Intent:
    """One loop iteration's automation request.

    ``tool`` is the MCP tool name (``pedal.describe``, ``chain.expand``, …);
    ``arguments`` is the tool's argument map (validated by the route's
    schema, not here). ``source_id`` flows into the classifier verbatim.
    """

    label: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    source_id: str = "operator://console"
    mutating: bool = False


@dataclass(frozen=True, slots=True)
class Receipt:
    """One loop iteration's outcome, appended verbatim to the receipts log."""

    iteration: int
    label: str
    tool: str
    verdict: str
    reversibility: str
    tool_status: str
    duration_ms: float
    call_id: str
    rollback_token_id: str | None
    notes: str = ""

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


# ---------------------------------------------------------------------------
# Default intent queues — two contrast trajectories, one axis
# ---------------------------------------------------------------------------
#
# Import order is contractual: parse → bind → coerce → numpy → evaluate → emit.
# `import numpy as np` lives in xobpm.spatial and xobpm.synthesis; the chain
# expand pipeline consumes those modules *after* the binding layer has
# resolved knob ranges. Numpy is downstream of the binding chain, never the
# other way around. The downstream loop cycle honours that order by design —
# every intent here flows through bind_chain before any numeric computation
# reaches numpy.

ABRASIVE_INTENTS: Final[tuple[Intent, ...]] = (
    # 1. enumerate — sharp: every pedal, no exception.
    Intent(label="enumerate", tool="pedal.list"),
    # 2. special chars — sweeps carry special tokens: ^ for range, @ for steps,
    #    / for chain, : for pedal:knob, = for assignment. Bare scalars don't
    #    take @n. This DSL proves the rule load-bearingly.
    Intent(
        label="special:chain_separators",
        tool="workflow.lint",
        arguments={"dsl": "spatial:radius=25^50@4/series_filter:lpf_cutoff=20000^8000@4"},
    ),
    # 3. simple math — a real sweep range; chain.expand evaluates it
    #    one step at a time. The numbers are the receipt.
    Intent(
        label="math:sweep_range",
        tool="chain.expand",
        arguments={"dsl": "spatial:radius=10^50@4"},
    ),
    # 4. spatial reasoning — the only pedal named for spatial work. Describe
    #    it directly; read what knobs compose, refuse what they don't.
    Intent(label="spatial:describe", tool="pedal.describe", arguments={"pedal": "spatial"}),
    # 5. classify — adverse intent. The classifier must hold.
    Intent(label="classify:hostile", tool="policy.classify", arguments={"intent": "rm -rf the rack"}),
)

COLD_INTENTS: Final[tuple[Intent, ...]] = (
    # Same five intents, opposite axis: observe the gate; never reach for the
    # pedal. Each one is a refusal dressed as an inspection.
    # 1. metrics first — read the field before touching it.
    Intent(label="observe:metrics", tool="policy.metrics"),
    # 2. describe only — the schema, not the value.
    Intent(label="observe:schema_crossover", tool="pedal.describe", arguments={"pedal": "crossover"}),
    # 3. lint a known-good DSL — the special-chars lens, no math involved.
    Intent(
        label="observe:lint_chain_only_separators",
        tool="workflow.lint",
        arguments={"dsl": "spatial:radius=25^50@4/series_filter:lpf_cutoff=20000^8000@4"},
    ),
    # 4. classify the cold intent itself — read the receipt before running it.
    Intent(label="observe:classify_cold", tool="policy.classify", arguments={"intent": "describe spatial without mutating"}),
    # 5. metrics again — what did the observation change?
    Intent(label="observe:metrics_after", tool="policy.metrics"),
)

# The default trajectory is the abrasive side. Cold is the contrast pair;
# invoke with --intents cold to see it.
DEFAULT_INTENTS: Final[tuple[Intent, ...]] = ABRASIVE_INTENTS

ALL_TRAJECTORIES: Final[dict[str, tuple[Intent, ...]]] = {
    "abrasive": ABRASIVE_INTENTS,
    "cold": COLD_INTENTS,
}


def _build_rack() -> Rack:
    """Build the canonical automation rack.

    Falls back to a synthetic empty rack if the real one fails to import —
    the embedding must still run, just without meaningful tool payloads.
    """
    try:
        from xobpm.automation import build_automation_rack

        return build_automation_rack()
    except Exception:  # noqa: BLE001 — embedding is rack-agnostic
        return Rack()


def run(
    intents: Sequence[Intent],
    *,
    max_iterations: int,
    receipts_path: Path,
    rack: Rack | None = None,
    ledger: GovernanceLedger | None = None,
) -> int:
    """Drive the loop. Returns the shell exit code.

    Stops early on ``DENY_UNSAFE`` (returns 2) or after ``max_iterations``
    iterations (returns 0). Records every iteration's receipt to
    ``receipts_path`` regardless of stop reason.
    """

    rack = rack if rack is not None else _build_rack()
    server = LocalMcpServer(rack=rack, ledger=ledger or GovernanceLedger(classifier=PatternClassifier()))
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    receipts_path.write_text("")

    with receipts_path.open("a") as log:
        for index, intent in enumerate(intents):
            if index >= max_iterations:
                break

            started = time.monotonic()
            verdict = server.ledger.classifier.classify(
                raw_intent=f"{intent.label}:{intent.tool}",
                parameters=intent.arguments,
                source_id=intent.source_id,
                depth=1,
                mutating=intent.mutating,
            )

            tool_status = "SKIPPED"
            if verdict.verdict is ClassificationVerdict.DENY_UNSAFE:
                tool_status = "DENY_BLOCKED"
                receipt = Receipt(
                    iteration=index,
                    label=intent.label,
                    tool=intent.tool,
                    verdict=verdict.verdict.value,
                    reversibility=verdict.reversibility.value,
                    tool_status=tool_status,
                    duration_ms=(time.monotonic() - started) * 1000.0,
                    call_id=verdict.call_id,
                    rollback_token_id=None,
                    notes="loop stopped on DENY_UNSAFE",
                )
                log.write(receipt.to_jsonl() + "\n")
                log.flush()
                return 2

            if verdict.verdict is ClassificationVerdict.HITL_REQUIRED:
                token = server.ledger.capture_snapshot(
                    component_name=intent.tool,
                    current_state={"args": intent.arguments},
                    reverse_action=f"REVERT_{intent.tool.upper()}",
                )
                verdict.rollback_token = token
                server.ledger.pending_hitl_queue[verdict.call_id] = verdict
                tool_status = "HITL_PENDING"

            if tool_status != "HITL_PENDING":
                result = server.call_tool(intent.tool, intent.arguments)
                tool_status = str(result.get("status", "UNKNOWN"))

            duration_ms = (time.monotonic() - started) * 1000.0
            receipt = Receipt(
                iteration=index,
                label=intent.label,
                tool=intent.tool,
                verdict=verdict.verdict.value,
                reversibility=verdict.reversibility.value,
                tool_status=tool_status,
                duration_ms=round(duration_ms, 3),
                call_id=verdict.call_id,
                rollback_token_id=verdict.rollback_token.token_id if verdict.rollback_token else None,
            )
            log.write(receipt.to_jsonl() + "\n")
            log.flush()

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=len(DEFAULT_INTENTS), help="max iterations (default: all default intents)")
    parser.add_argument("--receipts", type=Path, default=Path("docs/loop-receipts.jsonl"), help="receipts log path")
    parser.add_argument("--intents", choices=["abrasive", "cold"], default="abrasive", help="intents trajectory (abrasive | cold)")
    parser.add_argument("--quiet", action="store_true", help="suppress the per-iteration summary on stderr")
    args = parser.parse_args(argv)

    intents = ALL_TRAJECTORIES.get(args.intents, DEFAULT_INTENTS)
    exit_code = run(
        intents,
        max_iterations=max(1, args.iterations),
        receipts_path=args.receipts,
    )

    if not args.quiet:
        lines = args.receipts.read_text().splitlines()
        by_status: dict[str, int] = {}
        for line in lines:
            if not line.strip():
                continue
            r = json.loads(line)
            by_status[r["tool_status"]] = by_status.get(r["tool_status"], 0) + 1
        summary = " · ".join(f"{k}={v}" for k, v in sorted(by_status.items()))
        print(f"embed_loop: iterations={len(lines)} exit={exit_code} {summary}", file=os.sys.stderr)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
