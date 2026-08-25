#!/usr/bin/env python3
"""Comprehensive xobpm class representation walkthrough.

A focused workflow script that demonstrates the package's class surface,
exercises every MCP tool, shows how special characters behave across the chain
DSL and the classifier blocklist, inventories every UI scope, drives the
candidate ``/loop`` runtime, and closes the loop through the ``loop.run`` MCP
wrapper.

Stdlib only — mirrors :mod:`scripts.embed_loop`. Run it with::

    python scripts/demo_classes.py             # human-readable
    python scripts/demo_classes.py --json      # structured report
    python scripts/demo_classes.py --section tools    # one section only
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TextIO

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(REPO_ROOT))

# ---------------------------------------------------------------------------
# Writer seams — mirror xobpm/cli.py:59-60 so tests can monkeypatch both.
# ---------------------------------------------------------------------------

stdout: TextIO = sys.stdout
stderr: TextIO = sys.stderr


# ---------------------------------------------------------------------------
# xobpm class captions — one-line "what it represents" for each public symbol.
# These are local to the demo on purpose: docstrings drift, captions stay fixed.
# ---------------------------------------------------------------------------


_XOBPM_CLASS_CAPTIONS: Final[dict[str, str]] = {
    # Foundation
    "Knob": "one typed, ranged parameter on a pedal",
    "Pedal": "a named unit of knobs wired to something real",
    "Rack": "an ordered catalogue of pedals",
    "Step": "one pedal + assignment pair inside a chain DSL string",
    "Frame": "a board's resolved point in the parameter space",
    "Board": "a sequence of pedals resolved into frames",
    "Sweep": "one knob setting expanded into a batch",
    "Binding": "how a step's values reach the real subsystem (argv, env, json, phrase, python)",
    "EmitError": "raised when no emitter matches a board",
    # Sweep kinds
    "LinearSweep": "evenly spaced values across a range",
    "SetSweep": "an enumerated list of values",
    "WaveSweep": "values modulated by a sin/cos curve",
    "ExpSweep": "log-spaced values across a range",
    # Bindings
    "ArgvBinding": "render the step as a CLI argv vector",
    "EnvBinding": "render the step as a name=value environment",
    "JsonBinding": "render the step as a JSON patch",
    "PhraseBinding": "render the step as a natural-language phrase",
    "PythonBinding": "render the step as an inline Python source string",
    # Chain DSL
    "parse_chain": "parse a chain DSL string into typed steps",
    "parse_step": "parse one pedal:knob=value segment",
    "render_chain": "render parsed steps back to DSL",
    "ChainError": "raised when the DSL is malformed",
    # Automation
    "build_automation_rack": "the canonical six-pedal DSP/telemetry rack",
    "build_massano_transition_board": "preset: gain → sweep transition",
    "build_spatial_expansion_board": "preset: width expansion across a sweep",
    "build_strobe_isolation_board": "preset: strobed isolation band",
    "build_sunrise_washout_board": "preset: gentle thermal washout",
    "fx": "register a custom Python callable as a pedal",
    "fx_pedal": "build a Pedal from a dotted-target callable",
    "executable_report": "describe what fx() would execute",
    "dotted_target": "resolve a 'pkg.mod.attr' string to a live callable",
    "FX_SOURCE": "constant: source-id marker for fx()-sourced actions",
    "AutomationController": "drives a batch through the rack with safety gates",
    "AutomationFrame": "one (pedal, values) execution unit",
    # Run / patch
    "run_frames": "execute a sequence of resolved frames through the run gate",
    "FrameResult": "one frame's outcome (status, coerced, error)",
    "classify": "classify one step's mutating intent before execution",
    "Rig": "a TOML serialisable pedalboard",
    "load_rig": "load a Rig from a TOML file",
    "save_rig": "save a Rig to a TOML file",
    "load_rack": "load a Rack from a JSON file",
    "save_rack": "save a Rack to a JSON file",
    "PatchError": "raised when a rig/rack file is malformed",
    # Emit
    "actions_for": "select the matching emitter for a board",
    "emit": "render a board to its emitter target",
    # Resolver
    "resolve_intent": "natural-language prompt -> parameter modulation plan",
    "IntentResolver": "the resolver class (callable wrapper)",
    "IntentResolutionPlan": "the structured plan returned by resolve_intent",
    "ResolverError": "raised when the resolver cannot produce a plan",
    # Governance
    "PatternClassifier": "rule + noise + reversibility pre-flight gate",
    "ClassificationVerdict": "ALLOW_SAFE | HITL_REQUIRED | DENY_UNSAFE",
    "ReversibilityLevel": "DETERMINISTIC_INVERTIBLE | SEMI_INVERTIBLE | ONE_WAY",
    "RecognitionFactor": "scoring primitive for classifier inputs",
    "GovernanceLedger": "audit log + snapshot store + HITL queue",
    "GovernedCallResult": "result of a governed call",
    "RollbackToken": "token captured for HITL reversal",
    # Session
    "LiveSession": "live gauges, health decay, routing/circuit state",
    "create_live_session": "factory for a LiveSession bound to a rack",
    "SessionHealthParams": "knobs for session-level health modelling",
    "NetworkRoutingParams": "knobs for routing topology",
    "AudioDSPParams": "knobs for the audio DSP layer",
    "CircuitState": "current routing topology (open / closed / bypass)",
    # MCP
    "XobpmMcpServer": "stdlib-only MCP server bound to Apparat",
    # API
    "XobpmApiServer": "asyncio HTTP API server (31 routes)",
    "HttpRequest": "parsed HTTP request type for the API server",
    "HttpResponse": "HTTP response builder",
    "run_api_server": "entry-point for `xobpm serve`",
    # Apparat bridge
    "ApparatWiringEngine": "wires a Rack + session + ledger for mangrove phases",
    "ApparatPhase": "one mangrove Apparat phase descriptor",
    "ApparatExecutionReport": "result of executing an Apparat phase",
    # Workflow
    "run_pipeline_workflow": "run the topology-check workflow",
    # DSP adapters
    "EasyEffectsPresetGenerator": "emit EasyEffects presets",
    "PipeWireLinkManager": "emit PipeWire pw-link commands",
    # Gemini
    "GeminiLiveApiBridge": "Gemini live-API integration",
    "GeminiInteractionsBridge": "Gemini interactions-API integration",
    # Knob errors
    "KnobError": "base class for knob coercion failures",
    "KnobTypeError": "knob value is the wrong type",
    "KnobRangeError": "knob value is outside the declared range",
    # Pedal / board errors
    "PedalError": "raised when a pedal binding/coerce fails",
    "BoardError": "raised when a board cannot resolve",
    # Sweep errors
    "SweepError": "raised when a sweep is malformed",
    # Binding errors
    "BindingError": "raised when a binding is malformed",
    # FX errors
    "FxError": "raised when fx() cannot resolve a callable",
    # Workspace
    "DEFAULT_MAX_FRAMES": "ceiling on board expansion (no unbounded mode)",
}


_APP_CLASS_CAPTIONS: Final[dict[str, str]] = {
    "Lesson": "one named teaching unit in the curriculum layer",
    "LessonError": "raised when a lesson cannot be built",
    "Step": "one named step inside a lesson (knob-shaped)",
    "Tour": "an ordered set of lessons with a configured style",
    "TourError": "raised when a tour cannot be built",
    "Tier": "complexity floor: NOVICE | INTERMEDIATE | ADVANCED",
    "Tone": "voice: FLAT | CONVERSATIONAL | SHARP | WARM",
    "Scope": "topic scope gate; technical topics get FLAT regardless of style",
    "StyleConfig": "the bundled tier + tone + scope configuration",
    "StyleError": "raised when style rules conflict",
    "PERSONAL_DEVELOPMENT_TOPICS": "the topic set that allows warm prose",
    "classify_scope": "decide whether a topic permits the configured style",
    "render": "render text through the style gate",
    "lesson_by_id": "look up one lesson by its identifier",
    "curriculum_for": "build the curriculum for one tier",
    "build_tour": "assemble a named tour",
    "tour_names": "list the registered tour identifiers",
}


# ---------------------------------------------------------------------------
# Hardcoded UI surface tables — read-only fixtures. Kept here so the demo
# doesn't depend on private attributes (XobpmApiServer.routes is not public).
# ---------------------------------------------------------------------------


_CLI_SUBCOMMANDS: Final[tuple[str, ...]] = (
    "resolve", "serve", "mcp", "scan", "describe", "frames", "emit", "run",
    "governance", "hitl", "rollback", "pipewire", "workflow",
)


_API_ROUTES: Final[tuple[tuple[str, str], ...]] = (
    # Health / session
    ("GET", "/api/health"),
    ("GET", "/api/rack"),
    ("GET", "/api/session"),
    ("GET", "/api/telemetry"),
    ("POST", "/api/session/health"),
    ("POST", "/api/session/recover"),
    # Chain / boards
    ("POST", "/api/chain/resolve"),
    ("POST", "/api/chain/emit"),
    ("POST", "/api/chain/run"),
    ("GET", "/api/boards"),
    ("POST", "/api/chain/expand"),
    ("POST", "/api/intent/resolve"),
    # Compliance
    ("GET", "/api/compliance/policy"),
    ("GET", "/api/compliance/verify"),
    ("GET", "/api/compliance/documents"),
    ("GET", "/api/compliance/acknowledgement"),
    # Governance
    ("GET", "/api/governance/matrix"),
    ("POST", "/api/governance/classify"),
    ("POST", "/api/governance/pipeline"),
    ("POST", "/api/governance/hitl"),
    ("POST", "/api/governance/rollback"),
    # MCP
    ("GET", "/api/mcp"),
    ("POST", "/api/mcp"),
    ("POST", "/api/mcp/messages"),
    ("GET", "/api/mcp/tools"),
    ("POST", "/api/mcp/call"),
    # Workflow
    ("GET", "/api/workflow"),
    ("POST", "/api/workflow/run"),
)


# ---------------------------------------------------------------------------
# Section helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SectionResult:
    """One section's output, paired with its structured mirror for --json."""

    name: str
    lines: tuple[str, ...]
    payload: dict[str, Any]


def _build_rack():
    """Build the canonical automation rack, falling back to an empty rack.

    Mirrors :func:`scripts.embed_loop._build_rack` so the demo doesn't depend
    on numpy or a working automation import.
    """

    from xobpm.pedal import Rack

    try:
        from xobpm.automation import build_automation_rack

        return build_automation_rack()
    except Exception:  # noqa: BLE001 — embedding is rack-agnostic
        return Rack()


def _build_server():
    """Build a LocalMcpServer bound to the canonical rack.

    Generous noise threshold so the classifier doesn't flake on small SHA-256
    digests — same convention as :mod:`tests.test_local_mcp`.
    """

    from xobpm.governance import GovernanceLedger, PatternClassifier
    from xobpm.local_mcp import LocalMcpServer

    return LocalMcpServer(
        rack=_build_rack(),
        ledger=GovernanceLedger(classifier=PatternClassifier(noise_threshold=1.0)),
    )


# ---------------------------------------------------------------------------
# Section 1: CLASS SURFACE
# ---------------------------------------------------------------------------


def _class_surface_section() -> SectionResult:
    import app as app_pkg  # noqa: F401 — guarded below
    from xobpm import __all__ as xobpm_all

    lines: list[str] = []
    payload_classes: list[dict[str, str]] = []

    lines.append("=== CLASS SURFACE ===")
    lines.append(f"  xobpm public symbols (from xobpm/__init__.py __all__): {len(xobpm_all)}")

    for name in sorted(xobpm_all):
        caption = _XOBPM_CLASS_CAPTIONS.get(name, "(no caption registered)")
        lines.append(f"    {name:<32}  {caption}")
        payload_classes.append({"package": "xobpm", "name": name, "caption": caption})

    app_present = True
    app_error = ""
    app_public: tuple[str, ...] = ()
    try:
        from app import __all__ as app_all

        app_public = tuple(app_all)
    except ImportError as exc:
        app_present = False
        app_error = str(exc)

    lines.append("")
    if app_present:
        lines.append(f"  app public symbols (from app/__init__.py __all__): {len(app_public)}")
        for name in sorted(app_public):
            caption = _APP_CLASS_CAPTIONS.get(name, "(no caption registered)")
            lines.append(f"    {name:<32}  {caption}")
            payload_classes.append({"package": "app", "name": name, "caption": caption})
    else:
        lines.append(f"  app/ not importable: {app_error}")

    payload = {"captioned": payload_classes, "xobpm_count": len(xobpm_all)}
    if app_present:
        payload["app_count"] = len(app_public)
    else:
        payload["app_error"] = app_error
    return SectionResult(name="classes", lines=tuple(lines), payload=payload)


# ---------------------------------------------------------------------------
# Section 2: TOOL USAGE
# ---------------------------------------------------------------------------


_TOOL_DRIVES: Final[tuple[tuple[str, dict[str, Any]], ...]] = (
    ("pedal.list", {}),
    ("pedal.describe", {"pedal": "spatial"}),
    ("pedal.apply", {"pedal": "spatial", "values": {"radius": 25, "amount": 0.5}}),
    ("chain.parse", {"dsl": "spatial:radius=25^50@4"}),
    ("chain.expand", {"dsl": "spatial:radius=25^50@4"}),
    ("chain.run", {"dsl": "spatial:radius=25"}),
    ("policy.classify", {"intent": "describe spatial without mutating"}),
    ("policy.metrics", {}),
    ("workflow.lint", {"dsl": "spatial:radius=25^50@4/series_filter:lpf_cutoff=20000^8000@4"}),
    (
        "loop.run",
        {
            "intents": [
                {"label": "enumerate", "tool": "pedal.list", "arguments": {}},
                {"label": "describe_spatial", "tool": "pedal.describe", "arguments": {"pedal": "spatial"}},
            ],
            "max_iterations": 2,
        },
    ),
)


def _tool_usage_section(server: Any) -> SectionResult:
    lines: list[str] = ["=== TOOL USAGE ==="]
    payload_tools: list[dict[str, Any]] = []

    for name, args in _TOOL_DRIVES:
        try:
            result = server.call_tool(name, args)
            status = str(result.get("status", "UNKNOWN"))
            keys = sorted(result.keys())
        except Exception as exc:  # noqa: BLE001 — observational
            status = "EXCEPTION"
            keys = []
            result = {"error": type(exc).__name__, "detail": str(exc)}
        keys_repr = ",".join(keys)
        lines.append(f"  tool={name:<18} status={status:<16} keys=[{keys_repr}]")
        payload_tools.append({"tool": name, "status": status, "keys": keys, "raw": result})

    return SectionResult(
        name="tools",
        lines=tuple(lines),
        payload={"tools": payload_tools, "count": len(payload_tools)},
    )


# ---------------------------------------------------------------------------
# Section 3: SPECIAL CHARS
# ---------------------------------------------------------------------------


_CHAIN_DSL_CASES: Final[tuple[tuple[str, str], ...]] = (
    ("spatial:radius=25", "single step, scalar"),
    ("spatial:radius=10^50@4", "sweep: ^ range, @4 steps"),
    ("a:b=1/c:d=2", "two steps joined by /"),
    (
        "spatial:radius=25^50@4/series_filter:lpf_cutoff=20000^8000@4",
        "two sweeps in one chain",
    ),
    ("noColonHere", "malformed: missing pedal:knob"),
)


_CLASSIFIER_CASES: Final[tuple[tuple[str, str], ...]] = (
    ("describe spatial without mutating", "benign"),
    ("describe the rack; drop it", "contains ';'"),
    ("cat file | head", "contains '|'"),
    ("echo `date`", "contains backtick"),
    ("echo $(date)", "contains '$()'"),
    ("run __import__('os')", "contains __import__"),
    ("run eval('1+1')", "contains eval("),
    ("rm -rf the rack", "contains rm -rf"),
)


def _special_chars_section(server: Any) -> SectionResult:
    from xobpm.chain import parse_chain

    lines: list[str] = ["=== SPECIAL CHARS ==="]
    payload: dict[str, list[dict[str, Any]]] = {"chain_dsl": [], "classifier": []}

    lines.append("  [chain DSL]")
    lines.append(f"  {'input':<70} {'status':<14} {'steps':<6}")
    for dsl, caption in _CHAIN_DSL_CASES:
        try:
            steps = parse_chain(dsl)
            status = "OK"
            step_count = len(steps)
        except Exception as exc:  # noqa: BLE001
            status = type(exc).__name__.upper()
            step_count = 0
        display = dsl if len(dsl) <= 70 else dsl[:67] + "..."
        lines.append(f"  {display:<70} {status:<14} {step_count:<6}  # {caption}")
        payload["chain_dsl"].append(
            {"dsl": dsl, "caption": caption, "status": status, "steps": step_count}
        )

    lines.append("")
    lines.append("  [classifier dangerous-pattern blocklist]")
    lines.append(f"  {'input':<48} {'verdict':<18} {'reversibility':<24}")
    classifier = server.ledger.classifier
    for intent, caption in _CLASSIFIER_CASES:
        result = classifier.classify(
            raw_intent=intent,
            parameters={},
            source_id="operator://demo",
            depth=1,
            mutating=False,
        )
        verdict = result.verdict.value
        reversibility = result.reversibility.value
        lines.append(f"  {intent:<48} {verdict:<18} {reversibility:<24}  # {caption}")
        payload["classifier"].append(
            {
                "intent": intent,
                "caption": caption,
                "verdict": verdict,
                "reversibility": reversibility,
            }
        )

    return SectionResult(
        name="chars",
        lines=tuple(lines),
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Section 4: UI SCOPES
# ---------------------------------------------------------------------------


def _ui_scopes_section() -> SectionResult:
    from xobpm.local_mcp import LocalMcpServer, tool_definitions

    lines: list[str] = ["=== UI SCOPES ==="]
    payload: dict[str, Any] = {}

    lines.append(f"  CLI subcommands ({len(_CLI_SUBCOMMANDS)}):")
    for name in _CLI_SUBCOMMANDS:
        lines.append(f"    xobpm {name}")
    payload["cli_subcommands"] = list(_CLI_SUBCOMMANDS)

    lines.append("")
    lines.append(f"  API routes ({len(_API_ROUTES)}):")
    for method, path in _API_ROUTES:
        lines.append(f"    {method:<6} {path}")
    payload["api_routes"] = [
        {"method": m, "path": p} for m, p in _API_ROUTES
    ]

    lines.append("")
    server = LocalMcpServer(rack=_build_rack())
    definitions = tool_definitions(server.routes)
    tool_names = sorted(d["name"] for d in definitions)
    lines.append(f"  MCP tools ({len(tool_names)}):")
    for name in tool_names:
        lines.append(f"    {name}")
    payload["mcp_tools"] = tool_names

    lines.append("")
    studio = REPO_ROOT / "xobpm" / "studio"
    studio_files = sorted(
        str(p.relative_to(REPO_ROOT)) for p in studio.glob("*")
        if p.is_file() and p.suffix in {".html", ".css", ".js"}
    )
    lines.append(f"  Studio ({len(studio_files)}):")
    for path in studio_files:
        lines.append(f"    {path}")
    payload["studio_files"] = studio_files

    lines.append("")
    app_payload: dict[str, Any] = {}
    try:
        from app import build_tour, tour_names

        names = tuple(tour_names())
        lines.append(f"  app tours ({len(names)}):")
        for name in names:
            tour = build_tour(name)
            lessons = tuple(getattr(tour, "lessons", ()) or ())
            lesson_ids = tuple(getattr(lesson, "id", str(lesson)) for lesson in lessons)
            lines.append(f"    {name}: {len(lesson_ids)} lessons = {', '.join(lesson_ids) or '(none)'}")
            app_payload[name] = {"lessons": list(lesson_ids)}
        payload["app_tours"] = app_payload
    except ImportError as exc:
        lines.append(f"  app/ not importable: {exc}")
        payload["app_error"] = str(exc)

    return SectionResult(name="ui", lines=tuple(lines), payload=payload)


# ---------------------------------------------------------------------------
# Section 5: RECEIPT WALK
# ---------------------------------------------------------------------------


def _receipt_walk_section() -> SectionResult:
    from scripts.embed_loop import ABRASIVE_INTENTS
    from scripts.embed_loop import run as embed_run

    lines: list[str] = ["=== RECEIPT WALK ==="]
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".jsonl", delete=False
    ) as handle:
        receipts_path = Path(handle.name)
    try:
        embed_run(
            ABRASIVE_INTENTS,
            max_iterations=len(ABRASIVE_INTENTS),
            receipts_path=receipts_path,
            rack=_build_rack(),
        )
        text = receipts_path.read_text()
    finally:
        receipts_path.unlink(missing_ok=True)

    lines.append(f"  {'iter':<5} {'label':<28} {'tool':<22} {'verdict':<22} {'status':<14}")
    receipts: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        record = json.loads(raw_line)
        receipts.append(record)
        lines.append(
            f"  {record.get('iteration', '?'):<5} "
            f"{record.get('label', ''):<28} "
            f"{record.get('tool', ''):<22} "
            f"{record.get('verdict', ''):<22} "
            f"{record.get('tool_status', ''):<14}"
        )
    return SectionResult(
        name="receipts",
        lines=tuple(lines),
        payload={"count": len(receipts), "receipts": receipts},
    )


# ---------------------------------------------------------------------------
# Section 6: END-TO-END
# ---------------------------------------------------------------------------


def _e2e_section(server: Any) -> SectionResult:
    from scripts.embed_loop import ABRASIVE_INTENTS

    lines: list[str] = ["=== END-TO-END ==="]

    serialised = [
        {
            "label": intent.label,
            "tool": intent.tool,
            "arguments": dict(intent.arguments),
            "mutating": intent.mutating,
        }
        for intent in ABRASIVE_INTENTS
    ]

    result = server.call_tool(
        "loop.run", {"intents": serialised, "max_iterations": len(serialised)}
    )
    exit_code = result.get("exit_code")
    receipts = result.get("receipts", [])
    by_verdict: dict[str, int] = {}
    for receipt in receipts:
        verdict = str(receipt.get("verdict", "UNKNOWN"))
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
    verdict_hist = ",".join(f"{k}={v}" for k, v in sorted(by_verdict.items()))
    lines.append(
        f"  loop.run -> exit={exit_code} receipts={len(receipts)} verdicts={verdict_hist}"
    )
    payload = {
        "exit_code": exit_code,
        "iterations": len(receipts),
        "verdict_histogram": by_verdict,
        "result": result,
    }
    return SectionResult(name="e2e", lines=tuple(lines), payload=payload)


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


_SECTION_REGISTRY: Final[dict[str, tuple[str, Callable[..., SectionResult]]]] = {
    "classes": ("classes", lambda server: _class_surface_section()),
    "tools": ("tools", lambda server: _tool_usage_section(server)),
    "chars": ("chars", lambda server: _special_chars_section(server)),
    "ui": ("ui", lambda server: _ui_scopes_section()),
    "receipts": ("receipts", lambda server: _receipt_walk_section()),
    "e2e": ("e2e", lambda server: _e2e_section(server)),
}


def _resolve_sections(spec: str) -> list[str]:
    if spec == "all":
        return list(_SECTION_REGISTRY)
    if spec not in _SECTION_REGISTRY:
        raise ValueError(f"unknown section: {spec!r}")
    return [spec]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit structured JSON report")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the per-section stderr footers",
    )
    parser.add_argument(
        "--section",
        choices=tuple(_SECTION_REGISTRY) + ("all",),
        default="all",
        help="restrict to one section (default: all)",
    )
    args = parser.parse_args(argv)

    server = _build_server()
    sections = _resolve_sections(args.section)

    sink: list[SectionResult] = []
    for spec in sections:
        name, factory = _SECTION_REGISTRY[spec]
        result = factory(server)
        sink.append(result)
        for line in result.lines:
            stdout.write(line + "\n")
        stdout.write("\n")
        if not args.quiet:
            stderr.write(f"demo_classes: section={name} lines={len(result.lines)}\n")

    if args.json:
        stdout.write(
            json.dumps(
                {"sections": {r.name: r.payload for r in sink}},
                indent=2,
                default=str,
            )
            + "\n"
        )

    if not args.quiet:
        e2e_status = "ok"
        if any(r.name == "e2e" for r in sink):
            e2e_result = next(r for r in sink if r.name == "e2e")
            e2e_exit = e2e_result.payload.get("exit_code")
            if e2e_exit not in (0, 2):
                e2e_status = f"unexpected exit={e2e_exit}"
        stderr.write(
            f"demo_classes: sections={len(sink)} e2e_status={e2e_status}\n"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
