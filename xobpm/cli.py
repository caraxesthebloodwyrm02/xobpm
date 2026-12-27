"""The combined interface.

Verbs:

``scan``      harvest catalogs into a rack
``describe``  show what a rack holds
``frames``    resolve a board and report how many frames it expands to
``emit``      render a board to env | argv | json | phrase | plan
``run``       execute the read-only frames and defer the rest

Exit codes: ``0`` ok, ``1`` internal failure, ``2`` bad input, ``3`` every frame
was deferred because the board mutates.

``stdout`` is a module-level writer seam so tests can capture output without
touching the process — the same convention galvastron's ``cmd/tron`` uses.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

from ._version import __version__
from .board import DEFAULT_MAX_FRAMES, Board, BoardError
from .chain import ChainError
from .emit import EMITTERS, EmitError, emit
from .harvest import ADAPTERS, HarvestError
from .knob import KnobError
from .patch import PatchError, Rig, load_rack, load_rig, save_rack
from .paths import WorkspaceError
from .pedal import PedalError, Rack
from .resolver import IntentResolver, ResolverError, resolve_intent
from .run import DEFAULT_TIMEOUT, run_frames


class _StreamProxy:
    def __init__(self, is_stderr: bool = False):
        self._is_stderr = is_stderr

    def write(self, s: str) -> int:
        stream = sys.stderr if self._is_stderr else sys.stdout
        return stream.write(s)

    def flush(self) -> None:
        stream = sys.stderr if self._is_stderr else sys.stdout
        return stream.flush()

    def __getattr__(self, name: str) -> Any:
        stream = sys.stderr if self._is_stderr else sys.stdout
        return getattr(stream, name)


stdout: TextIO = _StreamProxy(False)  # type: ignore[assignment]
stderr: TextIO = _StreamProxy(True)   # type: ignore[assignment]

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_BAD_INPUT = 2
EXIT_ALL_DEFERRED = 3
EXIT_INTERNAL_FAIL = 1

RACK_ENV = "XOBPM_RACK"
DEFAULT_RACK = "rack.json"

# Every error this CLI turns into a clean message rather than a traceback.
_USER_ERRORS = (
    BoardError,
    ChainError,
    EmitError,
    HarvestError,
    KnobError,
    PatchError,
    PedalError,
    ResolverError,
    WorkspaceError,
)


def _rack_path(args: argparse.Namespace) -> Path:
    rack_arg = getattr(args, "rack", None)
    if rack_arg is not None:
        return Path(rack_arg)
    env_rack = os.environ.get(RACK_ENV)
    if env_rack is not None:
        return Path(env_rack)
    return Path(DEFAULT_RACK)


def _load_rack(args: argparse.Namespace) -> Rack:
    path = _rack_path(args)
    if not path.is_file():
        raise PatchError(
            f"no rack at {path}. Run `xobpm scan` first, or point --rack at one."
        )
    return load_rack(path)


def _boards(args: argparse.Namespace) -> list[Board]:
    """Resolve the requested board(s) from --chain or --rig."""
    max_frames = getattr(args, "max_frames", None)
    chain_arg = getattr(args, "chain", None)
    if chain_arg is not None:
        return [
            Board.from_chain(
                "chain",
                chain_arg,
                max_frames=DEFAULT_MAX_FRAMES if max_frames is None else max_frames,
            )
        ]
    rig_arg = getattr(args, "rig", None)
    if rig_arg is not None:
        rig: Rig = load_rig(rig_arg)
        board_arg = getattr(args, "board", None)
        boards = [rig.board(board_arg)] if board_arg is not None else list(rig.boards)
        if max_frames is not None:
            for board in boards:
                board.max_frames = max_frames
        return boards
    raise PatchError("nothing to resolve: pass --chain or --rig")


def cmd_scan(args: argparse.Namespace) -> int:
    catalogs = args.catalogs or sorted(ADAPTERS)
    unknown = [c for c in catalogs if c not in ADAPTERS]
    if unknown:
        print(
            f"unknown catalog(s) {unknown}; known: {sorted(ADAPTERS)}", file=stderr
        )
        return EXIT_BAD_INPUT

    rack = Rack()
    summary: list[str] = []
    failures: list[str] = []
    for name in catalogs:
        try:
            harvested = ADAPTERS[name]()
        except _USER_ERRORS as exc:
            failures.append(f"{name}: {exc}")
            continue
        prefix = f"{args.prefix}_" if args.prefix else ""
        try:
            rack.merge(harvested, prefix=prefix)
        except PedalError as exc:
            failures.append(f"{name}: {exc}")
            continue
        summary.append(f"  {name}: {len(harvested.pedals)} pedal(s)")

    for line in failures:
        print(f"skipped {line}", file=stderr)

    if not rack.pedals:
        print("harvested nothing; no rack written", file=stderr)
        return EXIT_FAILURE

    out = Path(args.out) if args.out else _rack_path(args)
    save_rack(rack, out)
    print(f"harvested {len(rack.pedals)} pedal(s) into {out}", file=stdout)
    for line in summary:
        print(line, file=stdout)
    mutating = [p.name for p in rack.pedals.values() if p.effective_mutates]
    if mutating:
        print(
            f"  {len(mutating)} mutating, never executed: {', '.join(sorted(mutating))}",
            file=stdout,
        )
    return EXIT_OK


def cmd_describe(args: argparse.Namespace) -> int:
    rack = _load_rack(args)
    if args.pedal:
        print(rack.get(args.pedal).render(), file=stdout)
        return EXIT_OK
    if args.json:
        print(json.dumps(rack.to_dict(), indent=2, sort_keys=True), file=stdout)
        return EXIT_OK
    for name in rack.names():
        print(rack.get(name).render(), file=stdout)
        print("", file=stdout)
    return EXIT_OK


def cmd_frames(args: argparse.Namespace) -> int:
    rack = _load_rack(args)
    for board in _boards(args):
        frames = board.resolve(rack)
        mutating = board.mutating(rack)
        note = (
            f" [{len(mutating)} mutating pedal(s): {', '.join(p.name for p in mutating)}]"
            if mutating
            else " [read-only]"
        )
        print(f"{board.name}: {len(frames)} frame(s){note}", file=stdout)
        if args.verbose:
            for frame in frames:
                print(f"  {frame.label()}  {json.dumps(frame.flat(), sort_keys=True)}", file=stdout)
    return EXIT_OK


def cmd_emit(args: argparse.Namespace) -> int:
    rack = _load_rack(args)
    chunks: list[str] = []
    for board in _boards(args):
        frames = board.resolve(rack)
        chunks.append(emit(args.target, board, rack, frames))
    payload = "".join(chunks)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"wrote {args.out}", file=stderr)
    else:
        stdout.write(payload)
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    rack = _load_rack(args)
    executed = 0
    deferred = 0
    failed = 0
    for board in _boards(args):
        frames = board.resolve(rack)
        for result in run_frames(board, rack, frames, timeout=args.timeout):
            if args.json:
                print(json.dumps(result.to_dict(), sort_keys=True), file=stdout)
            else:
                _print_result(board.name, result)
            match result.status:
                case "executed":
                    executed += 1
                case "deferred":
                    deferred += 1
                case _:
                    failed += 1
    print(
        f"{executed} executed, {deferred} deferred, {failed} failed", file=stderr
    )
    if failed:
        return EXIT_FAILURE
    if executed == 0 and deferred:
        return EXIT_ALL_DEFERRED
    return EXIT_OK


def _print_result(board_name: str, result: Any) -> None:
    head = f"{board_name}/{result.label}: {result.status}"
    if result.reason:
        head += f" — {result.reason}"
    print(head, file=stdout)
    for action in result.actions:
        line = f"    {action.pedal} [{action.kind}] {action.status}"
        if action.detail:
            line += f" — {action.detail}"
        if action.exit_code:
            line += f" (exit {action.exit_code})"
        print(line, file=stdout)
        if action.stderr:
            print(f"      stderr: {action.stderr.splitlines()[0][:160]}", file=stdout)


def cmd_serve(args: argparse.Namespace) -> int:
    from .api import run_api_server

    host = getattr(args, "host", "127.0.0.1")
    port = int(getattr(args, "port", 8080))
    run_api_server(host=host, port=port)
    return EXIT_OK


def cmd_workflow(args: argparse.Namespace) -> int:
    """Run baseline verification and state reconciliation workflow."""
    from .workflow_adapter import run_pipeline_workflow

    smoothing = getattr(args, "smoothing", 0.75)
    fail_fast = not getattr(args, "no_fail_fast", False)
    emit_json = getattr(args, "json", False)
    target_node = getattr(args, "node", None)
    interaction = getattr(args, "check_interaction", None)

    report = run_pipeline_workflow(
        smoothing=smoothing,
        fail_fast=fail_fast,
        target_node=target_node,
        check_interaction=interaction,
    )

    if emit_json or not sys.stdout.isatty():
        print(json.dumps(report, indent=2), file=stdout)
    else:
        status_tag = "PASSED" if report.get("success", report.get("ecosystem_healthy", report.get("allowed", False))) else "FAILED"
        wf_name = report.get("workflow_name", report.get("workflow", "WorkspacePipeline"))
        print(f"Workflow: {wf_name} [{status_tag}]", file=stdout)
        if "duration_ms" in report:
            print(f"Duration: {report.get('duration_ms')}ms", file=stdout)
        if "message" in report:
            print(f"Verdict: {report.get('message')}", file=stdout)

    is_ok = report.get("success", report.get("ecosystem_healthy", report.get("allowed", False)))
    return EXIT_OK if is_ok else EXIT_INTERNAL_FAIL


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import XobpmMcpServer

    if getattr(args, "sse", False):
        from .api import run_api_server
        host = getattr(args, "host", "127.0.0.1")
        port = int(getattr(args, "port", 8080))
        print(f"Starting xobpm MCP server over SSE at http://{host}:{port}/api/mcp ...", file=stderr)
        run_api_server(host=host, port=port)
    else:
        server = XobpmMcpServer()
        server.run_stdio_server(input_stream=sys.stdin, output_stream=sys.stdout)
    return EXIT_OK


def _query_daemon(path: str, method: str = "GET", body: dict | None = None) -> dict | None:
    """Attempts to dispatch command to running daemon on 127.0.0.1:8080."""
    import urllib.error
    import urllib.request

    url = f"http://127.0.0.1:8080{path}"
    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if body else {},
    )
    try:
        # noqa justification: S310 guards against attacker-controlled schemes
        # (file:, custom handlers). The scheme here is a literal `http://` in the
        # f-string above and the host is pinned to 127.0.0.1, so only `path` is
        # variable and it cannot reach the scheme. Not suppressible by config —
        # the rule is right to fire on urlopen generally.
        with urllib.request.urlopen(req, timeout=1.0) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def cmd_governance(args: argparse.Namespace) -> int:
    daemon_res = _query_daemon("/api/governance/matrix")
    if daemon_res is not None:
        metrics = daemon_res.get("metrics", {})
        if getattr(args, "json", False):
            print(json.dumps(daemon_res, indent=2), file=stdout)
        else:
            print("xobpm Apparat SISA Governance Matrix (Live Daemon):", file=stdout)
            print(f"  Allow Rate:             {metrics.get('allow_rate', 0.0):.1%}", file=stdout)
            print(f"  Total Invocations:      {metrics.get('total_calls', 0)}", file=stdout)
            print(f"  Pending HITL Tasks:     {metrics.get('pending_hitl_tasks', 0)}", file=stdout)
            print(f"  Active Rollback Tokens: {metrics.get('active_snapshots', 0)}", file=stdout)
        return EXIT_OK

    from .governance import GovernanceLedger

    ledger = GovernanceLedger()
    metrics = ledger.get_metrics()
    if getattr(args, "json", False):
        print(json.dumps(metrics, indent=2), file=stdout)
    else:
        print("xobpm Apparat SISA Governance Matrix (Local Instance):", file=stdout)
        print(f"  Allow Rate:             {metrics['allow_rate']:.1%}", file=stdout)
        print(f"  Total Invocations:      {metrics['total_calls']}", file=stdout)
        print(f"  Pending HITL Tasks:     {metrics['pending_hitl_tasks']}", file=stdout)
        print(f"  Active Rollback Tokens: {metrics['active_snapshots']}", file=stdout)
    return EXIT_OK


def cmd_hitl(args: argparse.Namespace) -> int:
    call_id = getattr(args, "call_id", None)
    action = getattr(args, "action", "status")
    reason = getattr(args, "reason", "Operator CLI action")

    # 1. Try live daemon
    if action in ["approve", "reject"] and call_id:
        decision = "APPROVE" if action == "approve" else "REJECT"
        daemon_res = _query_daemon(
            "/api/governance/hitl",
            method="POST",
            body={"call_id": call_id, "decision": decision, "reason": reason},
        )
        if daemon_res is not None:
            if daemon_res.get("status") == "APPROVED":
                print(f"✓ Approved HITL call on live daemon: {call_id}", file=stdout)
                return EXIT_OK
            elif daemon_res.get("status") == "REJECTED":
                print(f"✕ Rejected HITL call on live daemon: {call_id} (reason: {reason})", file=stdout)
                return EXIT_OK
            else:
                print(f"xobpm (daemon): {daemon_res.get('error', 'Call ID not found')}", file=stderr)
                return EXIT_FAILURE
    elif action == "status":
        daemon_res = _query_daemon("/api/governance/matrix")
        if daemon_res is not None:
            queue = daemon_res.get("pending_hitl_queue", [])
            print(f"Pending HITL Tasks on Live Daemon ({len(queue)}):", file=stdout)
            for call in queue:
                print(f"  [{call.get('call_id')}] {call.get('raw_intent')} (Source: {call.get('source_id')})", file=stdout)
            return EXIT_OK

    # 2. Local fallback
    from .governance import GovernanceLedger

    ledger = GovernanceLedger()
    if action == "approve" and call_id:
        approved = ledger.approve_hitl(call_id)
        if approved:
            print(f"✓ Approved HITL call: {call_id}", file=stdout)
            return EXIT_OK
        print(f"xobpm: Call ID {call_id!r} not found in local pending queue.", file=stderr)
        return EXIT_FAILURE
    elif action == "reject" and call_id:
        rejected = ledger.reject_hitl(call_id, reason=reason)
        if rejected:
            print(f"✕ Rejected HITL call: {call_id} (reason: {reason})", file=stdout)
            return EXIT_OK
        print(f"xobpm: Call ID {call_id!r} not found in local pending queue.", file=stderr)
        return EXIT_FAILURE
    else:
        print(f"Pending HITL Tasks (Local: {len(ledger.pending_hitl_queue)}):", file=stdout)
        for cid, call in ledger.pending_hitl_queue.items():
            print(f"  [{cid}] {call.raw_intent} (Source: {call.source_id})", file=stdout)
        return EXIT_OK


def cmd_rollback(args: argparse.Namespace) -> int:
    token_id = getattr(args, "token_id", None)
    if not token_id:
        print("xobpm rollback: missing required token_id argument", file=stderr)
        return EXIT_BAD_INPUT

    # 1. Try running daemon first
    daemon_res = _query_daemon(
        "/api/governance/rollback",
        method="POST",
        body={"token_id": token_id},
    )
    if daemon_res is not None:
        if daemon_res.get("status") == "ROLLED_BACK":
            print(f"✓ Successfully rolled back state via live daemon for token {token_id}:", file=stdout)
            print(json.dumps(daemon_res.get("restored_state", {}), indent=2), file=stdout)
            return EXIT_OK
        else:
            print(f"xobpm (daemon): {daemon_res.get('error', 'Invalid token')}", file=stderr)
            return EXIT_FAILURE

    # 2. Local fallback
    from .governance import GovernanceLedger

    ledger = GovernanceLedger()
    restored = ledger.rollback(token_id)
    if restored is not None:
        print(f"✓ Successfully rolled back state for token {token_id}:", file=stdout)
        print(json.dumps(restored, indent=2), file=stdout)
        return EXIT_OK
    print(f"xobpm: Invalid or already reverted rollback token {token_id!r}", file=stderr)
    return EXIT_FAILURE


def cmd_pipewire(args: argparse.Namespace) -> int:
    from .dsp_adapter import PipeWireLinkManager

    mode = getattr(args, "mode", "failover")
    app = getattr(args, "app", "xobpm-playback")
    pri = getattr(args, "primary", "alsa_output.pci-primary")
    fb = getattr(args, "fallback", "alsa_output.pci-fallback")

    if mode == "restore":
        cmds = PipeWireLinkManager.build_restore_plan(app, pri, fb)
    else:
        cmds = PipeWireLinkManager.build_failover_plan(app, pri, fb)

    print(f"# PipeWire {mode.upper()} link commands:", file=stdout)
    for c in cmds:
        print(c, file=stdout)
    return EXIT_OK


def cmd_resolve(args: argparse.Namespace) -> int:
    from .automation import build_automation_rack

    rack = None
    if getattr(args, "rack", None) is not None:
        rack = _load_rack(args)
    else:
        try:
            rack = _load_rack(args)
        except Exception:
            rack = build_automation_rack()

    resolver = IntentResolver(rack=rack)
    plan = resolver.resolve(args.prompt)

    if getattr(args, "json", False):
        print(json.dumps(plan.to_dict(), indent=2), file=stdout)
    else:
        print(plan.format_plan_preview(), file=stdout)

    if getattr(args, "execute", False):
        board = Board.from_chain("resolved_chain", plan.chain_dsl)
        frames = board.resolve(rack)
        results = run_frames(board, rack, frames)
        for res in results:
            for act in res.actions:
                status_icon = "✓" if act.status == "executed" else "⏸"
                print(f"{status_icon} [{act.pedal}] ({act.status}): {act.detail}", file=stdout)

    return EXIT_OK


def cmd_explain(args: argparse.Namespace) -> int:
    """Explain a prompt or chain, showing how the resolver interprets it."""
    from .automation import build_automation_rack

    prompt = args.prompt
    rack = None

    if getattr(args, "rack", None) is not None:
        rack = _load_rack(args)
    else:
        try:
            rack = _load_rack(args)
        except Exception:
            rack = build_automation_rack()

    plan = resolve_intent(prompt, rack=rack)

    if getattr(args, "json", False):
        print(json.dumps(plan.to_dict(), indent=2), file=stdout)
    else:
        print(plan.format_plan_preview(), file=stdout)

    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xobpm",
        description="Pedalboard control surface: typed knobs over scattered parameters, expanded into batch plans.",
    )
    parser.add_argument("--version", action="version", version=f"xobpm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_rack(p: argparse.ArgumentParser) -> None:
        p.add_argument("--rack", help=f"rack JSON (default ${RACK_ENV} or ./{DEFAULT_RACK})")

    def add_source(p: argparse.ArgumentParser) -> None:
        p.add_argument("--chain", help="inline chain, e.g. 'eq:master=0~127@8/tron_health'")
        p.add_argument("--rig", help="rig TOML holding one or more boards")
        p.add_argument("--board", help="board name within the rig (default: all)")
        p.add_argument("--max-frames", type=int, default=None, help="cap on resolved frames")

    p_resolve = sub.add_parser("resolve", help="resolve a semantic natural language prompt into a parameter modulation plan")
    p_resolve.add_argument("prompt", help="natural language prompt, e.g. 'tweak the @reverb and get some space'")
    p_resolve.add_argument("--json", action="store_true", help="output plan preview as JSON")
    p_resolve.add_argument("--execute", action="store_true", help="execute resolved read-only frames")
    add_rack(p_resolve)
    p_resolve.set_defaults(func=cmd_resolve)

    p_explain = sub.add_parser("explain", help="explain a prompt, showing how the resolver interprets it")
    p_explain.add_argument("prompt", help="natural language prompt to explain")
    p_explain.add_argument("--json", action="store_true", help="output plan as JSON")
    add_rack(p_explain)
    p_explain.set_defaults(func=cmd_explain)

    p_serve = sub.add_parser("serve", help="run the async REST API server")
    p_serve.add_argument("--host", default="127.0.0.1", help="host to bind to (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8080, help="port to listen on (default: 8080)")
    p_serve.set_defaults(func=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="run the pure stdlib Model Context Protocol (MCP) server")
    p_mcp.add_argument("--sse", action="store_true", help="run over SSE/HTTP instead of stdio")
    p_mcp.add_argument("--host", default="127.0.0.1", help="host for SSE mode (default: 127.0.0.1)")
    p_mcp.add_argument("--port", type=int, default=8080, help="port for SSE mode (default: 8080)")
    p_mcp.set_defaults(func=cmd_mcp)

    p_scan = sub.add_parser("scan", help="harvest catalogs into a rack")
    p_scan.add_argument("catalogs", nargs="*", help=f"any of: {', '.join(sorted(ADAPTERS))}")
    p_scan.add_argument("--out", help="where to write the rack JSON")
    p_scan.add_argument("--prefix", help="namespace harvested pedal names")
    add_rack(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_desc = sub.add_parser("describe", help="show what a rack holds")
    p_desc.add_argument("pedal", nargs="?", help="a single pedal to describe")
    p_desc.add_argument("--json", action="store_true", help="emit the rack as JSON")
    add_rack(p_desc)
    p_desc.set_defaults(func=cmd_describe)

    p_frames = sub.add_parser("frames", help="resolve a board and report its frame count")
    p_frames.add_argument("-v", "--verbose", action="store_true", help="list every frame")
    add_rack(p_frames)
    add_source(p_frames)
    p_frames.set_defaults(func=cmd_frames)

    p_emit = sub.add_parser("emit", help="render a board to a target")
    p_emit.add_argument(
        "--target", default="plan", choices=sorted(EMITTERS), help="output format (default: plan)"
    )
    p_emit.add_argument("--out", help="write to a file instead of stdout")
    add_rack(p_emit)
    add_source(p_emit)
    p_emit.set_defaults(func=cmd_emit)

    p_run = sub.add_parser("run", help="execute read-only frames; defer the rest")
    p_run.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="per-action timeout")
    p_run.add_argument("--json", action="store_true", help="emit results as JSONL")
    add_rack(p_run)
    add_source(p_run)
    p_run.set_defaults(func=cmd_run)

    p_gov = sub.add_parser("governance", help="inspect Apparat SISA governance matrix and metrics")
    p_gov.add_argument("--json", action="store_true", help="emit metrics as JSON")
    p_gov.set_defaults(func=cmd_governance)

    p_hitl = sub.add_parser("hitl", help="manage pending human-in-the-loop (HITL) approval queue")
    p_hitl.add_argument("--action", choices=["status", "approve", "reject"], default="status", help="action to perform")
    p_hitl.add_argument("--call-id", help="call ID to approve or reject")
    p_hitl.add_argument("--reason", default="Operator CLI approval", help="reason for approval/rejection")
    p_hitl.set_defaults(func=cmd_hitl)

    p_rbk = sub.add_parser("rollback", help="revert system state using a cryptographic rollback token")
    p_rbk.add_argument("token_id", help="rollback token ID")
    p_rbk.set_defaults(func=cmd_rollback)

    p_pw = sub.add_parser("pipewire", help="generate PipeWire pw-link failover/restore commands")
    p_pw.add_argument("--mode", choices=["failover", "restore"], default="failover", help="failover or restore routing")
    p_pw.add_argument("--app", default="xobpm-playback", help="source PipeWire application name")
    p_pw.add_argument("--primary", default="alsa_output.pci-primary", help="primary sink name")
    p_pw.add_argument("--fallback", default="alsa_output.pci-fallback", help="fallback sink name")
    p_pw.set_defaults(func=cmd_pipewire)

    # workflow
    p_wf = sub.add_parser(
        "workflow",
        help="execute the baseline workspace pipeline workflow",
        description="Runs baseline verification and equilibrium state reconciliation.",
    )
    p_wf.add_argument(
        "--smoothing",
        type=float,
        default=0.75,
        help="Dampening / smoothing factor (0.0 to 1.0, default 0.75)",
    )
    p_wf.add_argument(
        "--no-fail-fast",
        action="store_true",
        help="Continue running subsequent steps even if a required step fails",
    )
    p_wf.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON report",
    )
    p_wf.add_argument(
        "--node",
        choices=["galvastron", "mangrove", "xobpm", "playground", "sovereign_vault", "daft_punk_dsp"],
        help="Target specific tree node for granular calibration",
    )
    p_wf.add_argument(
        "--check-interaction",
        nargs=3,
        metavar=("SRC", "TGT", "CHANNEL"),
        help="Validate channel rules between two nodes (e.g. xobpm mangrove subprocess)",
    )
    p_wf.set_defaults(func=cmd_workflow)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except _USER_ERRORS as exc:
        print(f"xobpm: {exc}", file=stderr)
        return EXIT_BAD_INPUT
    except KeyboardInterrupt:
        print("xobpm: interrupted", file=stderr)
        return EXIT_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
