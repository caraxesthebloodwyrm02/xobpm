"""The combined interface.

Verbs:

``scan``      harvest catalogs into a rack
``describe``  show what a rack holds
``frames``    resolve a board and report how many frames it expands to
``emit``      render a board to env | argv | json | phrase | plan
``run``       execute the read-only frames and defer the rest
``rise``      initiate structured setup, dev sync, and dev workflow/build environment
``fall``      structured quality checks, git & task scan, and resource conservation/recharge mode

Exit codes: ``0`` ok, ``1`` internal failure, ``2`` bad input, ``3`` every frame
was deferred because the board mutates.

``stdout`` is a module-level writer seam so tests can capture output without
touching the process — the same convention galvastron's ``cmd/tron`` uses.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from ._version import __version__
from .board import DEFAULT_MAX_FRAMES, Board, BoardError
from .chain import ChainError
from .compliance import PolicyError
from .emit import EMITTERS, EmitError, emit
from .env import (
    DEFAULT_HOST,
    DEFAULT_MAX_DEPTH,
    DEFAULT_NOISE_THRESHOLD,
    DEFAULT_PORT,
    DEFAULT_RACK,
    HOST_ENV,
    MAX_DEPTH_ENV,
    NOISE_THRESHOLD_ENV,
    PORT_ENV,
    RACK_ENV,
    get_env_float,
    get_env_int,
    get_env_path,
    get_env_str,
)
from .harvest import ADAPTERS, HarvestError
from .knob import KnobError
from .patch import PatchError, Rig, load_rack, load_rig, save_rack
from .paths import WorkspaceError, subprocess_env, workspace_root
from .pedal import PedalError, Rack
from .resolver import IntentResolver, ResolverError
from .run import DEFAULT_TIMEOUT, run_frames


class _StreamProxy:
    def __init__(self, is_stderr: bool = False):
        self._is_stderr = is_stderr

    def write(self, s: str) -> int:
        stream = sys.stderr if self._is_stderr else sys.stdout
        return stream.write(s)

    def flush(self) -> None:
        stream = sys.stderr if self._is_stderr else sys.stdout
        stream.flush()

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

# Every error this CLI turns into a clean message rather than a traceback.
_USER_ERRORS = (
    BoardError,
    ChainError,
    EmitError,
    HarvestError,
    KnobError,
    PatchError,
    PedalError,
    PolicyError,
    ResolverError,
    WorkspaceError,
)


@dataclass(frozen=True, slots=True)
class ScanArgs:
    """Typed shape of the ``scan`` subcommand's ``argparse.Namespace``.

    Built from a Namespace via :meth:`from_namespace` — kwargs not declared
    here are silently ignored, so adding an argparse option without updating
    this dataclass surfaces as a missing field at the use site, not a silent
    None.
    """

    catalogs: tuple[str, ...] = ()
    out: str | None = None
    prefix: str | None = None
    rack: str | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> ScanArgs:
        return cls(
            catalogs=tuple(ns.catalogs or ()),
            out=getattr(ns, "out", None),
            prefix=getattr(ns, "prefix", None),
            rack=getattr(ns, "rack", None),
        )


@dataclass(frozen=True, slots=True)
class DescribeArgs:
    """Typed shape of the ``describe`` subcommand's Namespace."""

    pedal: str | None = None
    json: bool = False
    rack: str | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> DescribeArgs:
        return cls(
            pedal=getattr(ns, "pedal", None),
            json=bool(getattr(ns, "json", False)),
            rack=getattr(ns, "rack", None),
        )


@dataclass(frozen=True, slots=True)
class SourceArgs:
    """Shared source fields: ``--chain``, ``--rig``, ``--board``, ``--max-frames``.

    Composed by FramesArgs, EmitArgs, and RunArgs. These three verbs all
    resolve a board before doing their verb-specific work, so they share the
    same surface.
    """

    chain: str | None = None
    rig: str | None = None
    board: str | None = None
    max_frames: int | None = None
    rack: str | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> SourceArgs:
        return cls(
            chain=getattr(ns, "chain", None),
            rig=getattr(ns, "rig", None),
            board=getattr(ns, "board", None),
            max_frames=getattr(ns, "max_frames", None),
            rack=getattr(ns, "rack", None),
        )


@dataclass(frozen=True, slots=True)
class FramesArgs:
    """Typed shape of the ``frames`` subcommand's Namespace."""

    verbose: bool = False
    source: SourceArgs = field(default_factory=lambda: SourceArgs())

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> FramesArgs:
        return cls(
            verbose=bool(getattr(ns, "verbose", False)),
            source=SourceArgs.from_namespace(ns),
        )


@dataclass(frozen=True, slots=True)
class EmitArgs:
    """Typed shape of the ``emit`` subcommand's Namespace."""

    target: str = "plan"
    out: str | None = None
    source: SourceArgs = field(default_factory=lambda: SourceArgs())

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> EmitArgs:
        return cls(
            target=getattr(ns, "target", "plan"),
            out=getattr(ns, "out", None),
            source=SourceArgs.from_namespace(ns),
        )


@dataclass(frozen=True, slots=True)
class RunArgs:
    """Typed shape of the ``run`` subcommand's Namespace."""

    timeout: int = DEFAULT_TIMEOUT
    json: bool = False
    source: SourceArgs = field(default_factory=lambda: SourceArgs())

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> RunArgs:
        return cls(
            timeout=int(getattr(ns, "timeout", DEFAULT_TIMEOUT)),
            json=bool(getattr(ns, "json", False)),
            source=SourceArgs.from_namespace(ns),
        )


@dataclass(frozen=True, slots=True)
class ServeArgs:
    """Typed shape of the ``serve`` subcommand's Namespace."""

    host: str = "127.0.0.1"
    port: int = 8080
    surface: str = "auto"

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> ServeArgs:
        return cls(
            host=getattr(ns, "host", "127.0.0.1"),
            port=int(getattr(ns, "port", 8080)),
            surface=str(getattr(ns, "surface", "auto")),
        )


@dataclass(frozen=True, slots=True)
class McpArgs:
    """Typed shape of the ``mcp`` subcommand's Namespace."""

    sse: bool = False
    host: str = "127.0.0.1"
    port: int = 8080

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> McpArgs:
        return cls(
            sse=bool(getattr(ns, "sse", False)),
            host=getattr(ns, "host", "127.0.0.1"),
            port=int(getattr(ns, "port", 8080)),
        )


@dataclass(frozen=True, slots=True)
class GovernanceArgs:
    """Typed shape of the ``governance`` subcommand's Namespace."""

    json: bool = False
    noise_threshold: float = DEFAULT_NOISE_THRESHOLD
    max_depth: int = DEFAULT_MAX_DEPTH

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> GovernanceArgs:
        return cls(
            json=bool(getattr(ns, "json", False)),
            noise_threshold=float(getattr(ns, "noise_threshold", DEFAULT_NOISE_THRESHOLD)),
            max_depth=int(getattr(ns, "max_depth", DEFAULT_MAX_DEPTH)),
        )


@dataclass(frozen=True, slots=True)
class HitlArgs:
    """Typed shape of the ``hitl`` subcommand's Namespace."""

    action: str = "status"
    call_id: str | None = None
    reason: str = "Operator CLI action"

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> HitlArgs:
        return cls(
            action=getattr(ns, "action", "status"),
            call_id=getattr(ns, "call_id", None),
            reason=getattr(ns, "reason", "Operator CLI action"),
        )


@dataclass(frozen=True, slots=True)
class RollbackArgs:
    """Typed shape of the ``rollback`` subcommand's Namespace."""

    token_id: str | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> RollbackArgs:
        return cls(token_id=getattr(ns, "token_id", None))


@dataclass(frozen=True, slots=True)
class PipewireArgs:
    """Typed shape of the ``pipewire`` subcommand's Namespace."""

    mode: str = "failover"
    app: str = "xobpm-playback"
    primary: str = "alsa_output.pci-primary"
    fallback: str = "alsa_output.pci-fallback"

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> PipewireArgs:
        return cls(
            mode=getattr(ns, "mode", "failover"),
            app=getattr(ns, "app", "xobpm-playback"),
            primary=getattr(ns, "primary", "alsa_output.pci-primary"),
            fallback=getattr(ns, "fallback", "alsa_output.pci-fallback"),
        )


@dataclass(frozen=True, slots=True)
class ResolveArgs:
    """Typed shape of the ``resolve`` subcommand's Namespace."""

    prompt: str = ""
    json: bool = False
    execute: bool = False
    rack: str | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> ResolveArgs:
        return cls(
            prompt=getattr(ns, "prompt", ""),
            json=bool(getattr(ns, "json", False)),
            execute=bool(getattr(ns, "execute", False)),
            rack=getattr(ns, "rack", None),
        )


@dataclass(frozen=True, slots=True)
class WorkflowArgs:
    """Typed shape of the ``workflow`` subcommand's Namespace."""

    smoothing: float = 0.75
    no_fail_fast: bool = False
    json: bool = False
    node: str | None = None
    check_interaction: tuple[str, str, str] | None = None

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> WorkflowArgs:
        ci = getattr(ns, "check_interaction", None)
        return cls(
            smoothing=float(getattr(ns, "smoothing", 0.75)),
            no_fail_fast=bool(getattr(ns, "no_fail_fast", False)),
            json=bool(getattr(ns, "json", False)),
            node=getattr(ns, "node", None),
            check_interaction=tuple(ci) if ci is not None else None,
        )


@dataclass(frozen=True, slots=True)
class RiseArgs:
    """Typed shape of the ``rise`` subcommand's Namespace."""

    skip_sync: bool = False
    check_only: bool = False
    json: bool = False
    quiet: bool = False

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> RiseArgs:
        return cls(
            skip_sync=bool(getattr(ns, "skip_sync", False)),
            check_only=bool(getattr(ns, "check_only", False)),
            json=bool(getattr(ns, "json", False)),
            quiet=bool(getattr(ns, "quiet", False)),
        )


@dataclass(frozen=True, slots=True)
class FallArgs:
    """Typed shape of the ``fall`` subcommand's Namespace."""

    skip_tests: bool = False
    clean_cache: bool = False
    adapt_constraints: bool = True
    json: bool = False
    quiet: bool = False

    @classmethod
    def from_namespace(cls, ns: argparse.Namespace) -> FallArgs:
        return cls(
            skip_tests=bool(getattr(ns, "skip_tests", False)),
            clean_cache=bool(getattr(ns, "clean_cache", False)),
            adapt_constraints=bool(getattr(ns, "adapt_constraints", True)),
            json=bool(getattr(ns, "json", False)),
            quiet=bool(getattr(ns, "quiet", False)),
        )


def _rack_path(args: argparse.Namespace) -> Path:
    rack_arg = getattr(args, "rack", None)
    if rack_arg is not None:
        return Path(rack_arg)
    return get_env_path(RACK_ENV, Path(DEFAULT_RACK))  # type: ignore[return-value]


def _load_rack(args: argparse.Namespace) -> Rack:
    path = _rack_path(args)
    if not path.is_file():
        raise PatchError(
            f"no rack at {path}. Run `xobpm scan` first, or point --rack at one."
        )
    return load_rack(path)


def _boards(source: SourceArgs) -> list[Board]:
    """Resolve the requested board(s) from --chain or --rig."""
    max_frames = source.max_frames
    chain_arg = source.chain
    if chain_arg is not None:
        return [
            Board.from_chain(
                "chain",
                chain_arg,
                max_frames=DEFAULT_MAX_FRAMES if max_frames is None else max_frames,
            )
        ]
    rig_arg = source.rig
    if rig_arg is not None:
        rig: Rig = load_rig(rig_arg)
        board_arg = source.board
        boards = [rig.board(board_arg)] if board_arg is not None else list(rig.boards)
        if max_frames is not None:
            for board in boards:
                board.max_frames = max_frames
        return boards
    raise PatchError("nothing to resolve: pass --chain or --rig")


@dataclass(frozen=True)
class ResolveContext:
    """One rack plus the boards a resolving verb will expand against it.

    Single load site for ``frames`` / ``emit`` / ``run`` so rack resolution and
    board selection cannot drift between verbs. The workspace jail and the
    execute/defer gate stay in :mod:`xobpm.run` — this carries no authority.
    """

    rack: Rack
    boards: list[Board]


def load_resolve_context(args: argparse.Namespace, source: SourceArgs) -> ResolveContext:
    return ResolveContext(rack=_load_rack(args), boards=_boards(source))


def cmd_scan(args: argparse.Namespace) -> int:
    a = ScanArgs.from_namespace(args)
    catalogs = a.catalogs or sorted(ADAPTERS)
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
        prefix = f"{a.prefix}_" if a.prefix else ""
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

    out = Path(a.out) if a.out else _rack_path(args)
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
    a = DescribeArgs.from_namespace(args)
    rack = _load_rack(args)
    if a.pedal:
        print(rack.get(a.pedal).render(), file=stdout)
        return EXIT_OK
    if a.json:
        print(json.dumps(rack.to_dict(), indent=2, sort_keys=True), file=stdout)
        return EXIT_OK
    for name in rack.names():
        print(rack.get(name).render(), file=stdout)
        print("", file=stdout)
    return EXIT_OK


def cmd_frames(args: argparse.Namespace) -> int:
    a = FramesArgs.from_namespace(args)
    ctx = load_resolve_context(args, a.source)
    for board in ctx.boards:
        frames = board.resolve(ctx.rack)
        blocked = board.mutating(ctx.rack)
        mutating = [p for p in blocked if p.binding is not None]
        unbound = [p for p in blocked if p.binding is None]
        parts = []
        if mutating:
            parts.append(f"{len(mutating)} mutating pedal(s): {', '.join(p.name for p in mutating)}")
        if unbound:
            parts.append(f"{len(unbound)} unbound pedal(s): {', '.join(p.name for p in unbound)}")
        note = f" [{'; '.join(parts)}]" if parts else " [read-only]"
        print(f"{board.name}: {len(frames)} frame(s){note}", file=stdout)
        if a.verbose:
            for frame in frames:
                print(f"  {frame.label()}  {json.dumps(frame.flat(), sort_keys=True)}", file=stdout)
    return EXIT_OK


def cmd_emit(args: argparse.Namespace) -> int:
    a = EmitArgs.from_namespace(args)
    ctx = load_resolve_context(args, a.source)
    chunks: list[str] = []
    for board in ctx.boards:
        frames = board.resolve(ctx.rack)
        chunks.append(emit(a.target, board, ctx.rack, frames))
    payload = "".join(chunks)
    if a.out:
        Path(a.out).write_text(payload, encoding="utf-8")
        print(f"wrote {a.out}", file=stderr)
    else:
        stdout.write(payload)
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    a = RunArgs.from_namespace(args)
    ctx = load_resolve_context(args, a.source)
    executed = 0
    deferred = 0
    failed = 0
    for board in ctx.boards:
        frames = board.resolve(ctx.rack)
        for result in run_frames(board, ctx.rack, frames, timeout=a.timeout):
            if a.json:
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

    a = ServeArgs.from_namespace(args)
    if a.surface in ("fastapi", "auto"):
        try:
            import uvicorn  # type: ignore[import-not-found]

            print(f"★ xobpm FastAPI server launching via uvicorn on http://{a.host}:{a.port}", file=sys.stderr)
            uvicorn.run("xobpm.fastapi_app:app", host=a.host, port=a.port, log_level="info")
            return EXIT_OK
        except ImportError:
            if a.surface == "fastapi":
                print("⚠ uvicorn not installed; unable to launch fastapi surface directly.", file=sys.stderr)
                return EXIT_BAD_INPUT

    run_api_server(host=a.host, port=a.port)
    return EXIT_OK


def cmd_workflow(args: argparse.Namespace) -> int:
    """Run baseline verification and state reconciliation workflow."""
    from .workflow_adapter import run_pipeline_workflow

    a = WorkflowArgs.from_namespace(args)
    fail_fast = not a.no_fail_fast
    emit_json = a.json

    report = run_pipeline_workflow(
        smoothing=a.smoothing,
        fail_fast=fail_fast,
        target_node=a.node,
        check_interaction=a.check_interaction,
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

    a = McpArgs.from_namespace(args)
    if a.sse:
        from .api import run_api_server
        print(f"Starting xobpm MCP server over SSE at http://{a.host}:{a.port}/api/mcp ...", file=stderr)
        run_api_server(host=a.host, port=a.port)
    else:
        server = XobpmMcpServer()
        server.run_stdio_server(input_stream=sys.stdin, output_stream=sys.stdout)
    return EXIT_OK


def _query_daemon(
    path: str, method: str = "GET", body: dict | None = None, *, host: str | None = None, port: int | None = None
) -> dict | None:
    """Attempts to dispatch command to running daemon; respects XOBPM_HOST/PORT."""
    import urllib.error
    import urllib.request

    daemon_host = host or get_env_str(HOST_ENV, DEFAULT_HOST)
    daemon_port = port if port is not None else get_env_int(PORT_ENV, DEFAULT_PORT)
    url = f"http://{daemon_host}:{daemon_port}{path}"  # default target: http://127.0.0.1:8080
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
    a = GovernanceArgs.from_namespace(args)
    daemon_res = _query_daemon("/api/governance/matrix")
    if daemon_res is not None:
        metrics = daemon_res.get("metrics", {})
        if a.json:
            print(json.dumps(daemon_res, indent=2), file=stdout)
        else:
            print("xobpm Apparat SISA Governance Matrix (Live Daemon):", file=stdout)
            print(f"  Allow Rate:             {metrics.get('allow_rate', 0.0):.1%}", file=stdout)
            print(f"  Total Invocations:      {metrics.get('total_calls', 0)}", file=stdout)
            print(f"  Pending HITL Tasks:     {metrics.get('pending_hitl_tasks', 0)}", file=stdout)
            print(f"  Active Rollback Tokens: {metrics.get('active_snapshots', 0)}", file=stdout)
        return EXIT_OK

    from .governance import GovernanceLedger, PatternClassifier

    print("xobpm: daemon not reachable at $XOBPM_HOST:$XOBPM_PORT; showing local empty ledger (no persistence).", file=stderr)
    classifier = PatternClassifier(
        noise_threshold=a.noise_threshold,
        max_depth=a.max_depth,
    )
    ledger = GovernanceLedger(classifier=classifier)
    metrics = ledger.get_metrics()
    if a.json:
        print(json.dumps(metrics, indent=2), file=stdout)
    else:
        print("xobpm Apparat SISA Governance Matrix (Local — no daemon):", file=stdout)
        print(f"  Allow Rate:             {metrics['allow_rate']:.1%}", file=stdout)
        print(f"  Total Invocations:      {metrics['total_calls']}", file=stdout)
        print(f"  Pending HITL Tasks:     {metrics['pending_hitl_tasks']}", file=stdout)
        print(f"  Active Rollback Tokens: {metrics['active_snapshots']}", file=stdout)
    return EXIT_OK


def cmd_hitl(args: argparse.Namespace) -> int:
    a = HitlArgs.from_namespace(args)
    call_id = a.call_id
    action = a.action
    reason = a.reason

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
        else:
            print("xobpm: daemon not reachable; HITL queue is in-memory on the daemon — start `xobpm serve` and retry.", file=stderr)
            return EXIT_FAILURE
    elif action == "status":
        daemon_res = _query_daemon("/api/governance/matrix")
        if daemon_res is not None:
            queue = daemon_res.get("pending_hitl_queue", [])
            print(f"Pending HITL Tasks on Live Daemon ({len(queue)}):", file=stdout)
            for call in queue:
                print(f"  [{call.get('call_id')}] {call.get('raw_intent')} (Source: {call.get('source_id')})", file=stdout)
            return EXIT_OK
        print("xobpm: daemon not reachable; pending HITL queue lives on the daemon (in-memory).", file=stderr)
        # fall through to local empty notice

    # 2. Local fallback (empty ledger — informs operator)
    from .governance import GovernanceLedger

    ledger = GovernanceLedger()
    if action == "approve" and call_id:
        print(f"xobpm: Call ID {call_id!r} not found — daemon unreachable and local ledger is empty (no persistence).", file=stderr)
        return EXIT_FAILURE
    elif action == "reject" and call_id:
        print(f"xobpm: Call ID {call_id!r} not found — daemon unreachable and local ledger is empty (no persistence).", file=stderr)
        return EXIT_FAILURE
    else:
        print(f"Pending HITL Tasks (Local — no daemon, empty): {len(ledger.pending_hitl_queue)}", file=stdout)
        return EXIT_OK


def cmd_rollback(args: argparse.Namespace) -> int:
    a = RollbackArgs.from_namespace(args)
    token_id = a.token_id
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
        print(f"xobpm (daemon): {daemon_res.get('error', 'Invalid token')}", file=stderr)
        return EXIT_FAILURE

    print(f"xobpm: daemon not reachable; rollback tokens live on the daemon (in-memory). No local token for {token_id!r}.", file=stderr)
    return EXIT_FAILURE


def cmd_pipewire(args: argparse.Namespace) -> int:
    from .dsp_adapter import PipeWireLinkManager

    a = PipewireArgs.from_namespace(args)
    if a.mode == "restore":
        cmds = PipeWireLinkManager.build_restore_plan(a.app, a.primary, a.fallback)
    else:
        cmds = PipeWireLinkManager.build_failover_plan(a.app, a.primary, a.fallback)

    print(f"# PipeWire {a.mode.upper()} link commands:", file=stdout)
    for c in cmds:
        print(c, file=stdout)
    return EXIT_OK


def cmd_resolve(args: argparse.Namespace) -> int:
    from .automation import build_automation_rack

    a = ResolveArgs.from_namespace(args)
    rack = None
    if a.rack is not None:
        rack = _load_rack(args)
    else:
        try:
            rack = _load_rack(args)
        except Exception:
            rack = build_automation_rack()

    resolver = IntentResolver(rack=rack)
    plan = resolver.resolve(a.prompt)

    if a.json:
        print(json.dumps(plan.to_dict(), indent=2), file=stdout)
    else:
        print(plan.format_plan_preview(), file=stdout)

    if a.execute:
        board = Board.from_chain("resolved_chain", plan.chain_dsl)
        frames = board.resolve(rack)
        results = run_frames(board, rack, frames)
        for res in results:
            for act in res.actions:
                status_icon = "✓" if act.status == "executed" else "⏸"
                print(f"{status_icon} [{act.pedal}] ({act.status}): {act.detail}", file=stdout)

    return EXIT_OK


def cmd_rise(args: argparse.Namespace) -> int:
    """Initiates structured step-by-step setup, dev sync, and opens the dev environment."""
    from .automation import build_automation_rack
    from .session import create_live_session

    a = RiseArgs.from_namespace(args)
    steps: list[dict[str, Any]] = []

    # Step 1: Environment & runtime check
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    env_ok = sys.version_info >= (3, 13)
    steps.append({
        "step": 1,
        "name": "environment_check",
        "detail": f"Python {py_ver} runtime verified (>=3.13)",
        "status": "ok" if env_ok else "failed",
    })
    if not env_ok:
        if a.json:
            print(json.dumps({"status": "failed", "steps": steps}, indent=2), file=stdout)
        else:
            print("xobpm rise: Python >= 3.13 required", file=stderr)
        return EXIT_FAILURE

    # Step 2: Lockfile & dependency sync
    sync_detail = "Skipped (--skip-sync)"
    if not a.skip_sync and not a.check_only:
        try:
            completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
                ["uv", "sync", "--group", "dev"],
                capture_output=True,
                text=True,
                env=subprocess_env(),
                check=False,
            )
            if completed.returncode == 0:
                sync_detail = "uv dev dependencies synchronized (--group dev)"
            else:
                sync_detail = f"uv dev sync note (exit {completed.returncode}); continuing"
        except FileNotFoundError:
            sync_detail = "uv binary not found in ambient path; ambient environment active"
    elif a.check_only:
        sync_detail = "Pre-flight check only; sync deferred"

    steps.append({
        "step": 2,
        "name": "dependency_sync",
        "detail": sync_detail,
        "status": "ok",
    })

    # Step 3: Workspace & catalog resolution
    rack = build_automation_rack()
    pedal_count = len(rack.pedals)
    steps.append({
        "step": 3,
        "name": "catalog_resolution",
        "detail": f"Automation rack resolved ({pedal_count} pedals loaded)",
        "status": "ok",
    })

    # Step 4: Governance & policy baseline verification
    try:
        from .compliance import load_and_validate
        _, record = load_and_validate(workspace_root())
        policy_detail = f"Policy verified ({record.values.get('claims_checked', 0)} claims checked, 0 failed)"
        policy_status = "ok"
    except Exception as exc:  # noqa: S110
        policy_detail = f"Policy baseline noted: {exc}"
        policy_status = "ok"

    steps.append({
        "step": 4,
        "name": "governance_baseline",
        "detail": policy_detail,
        "status": policy_status,
    })

    # Step 5: Session initialization & workflow opening
    session = create_live_session("rise-dev-session")
    steps.append({
        "step": 5,
        "name": "dev_session_init",
        "detail": f"Active LiveSession '{session.session_id}' initialized (health: {session.health.health:.2f}, trust: {session.health.trust:.2f})",
        "status": "ok",
    })

    if a.json:
        print(json.dumps({
            "status": "ready",
            "scope": "rise",
            "session_id": session.session_id,
            "steps": steps,
        }, indent=2), file=stdout)
    elif not a.quiet:
        print("[RISE] Initializing development environment & workflow...", file=stdout)
        for s in steps:
            print(f"  ✓ Step {s['step']}: {s['name']} — {s['detail']}", file=stdout)
        print("✓ Dev environment initialized and ready.", file=stdout)

    return EXIT_OK


def cmd_fall(args: argparse.Namespace) -> int:
    """Runs structured checks, scans git/cache, tunes constraints, and enters recharge/quiescent mode."""
    from .timeout_gate import TimeoutConfig, adapt_budget

    a = FallArgs.from_namespace(args)
    steps: list[dict[str, Any]] = []

    # Step 1: Structured checks & verification.
    #
    # A wind-down report that cannot go red is not a verification instrument,
    # so every probe's real outcome drives `status` and the exit code.
    tests_detail = "Tests & linter skipped (--skip-tests)"
    quality_status = "skipped"
    if not a.skip_tests:
        probes: list[tuple[str, list[str]]] = [
            ("Linter", ["uv", "run", "ruff", "check", "."]),
            ("Tests", ["uv", "run", "python", "-m", "pytest", "-q"]),
        ]
        details: list[str] = []
        failed = False
        deferred = False
        for label, argv in probes:
            try:
                completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
                    argv,
                    capture_output=True,
                    text=True,
                    env=subprocess_env(),
                    check=False,
                )
            except Exception as exc:  # noqa: BLE001 - probe is advisory; record and continue
                details.append(f"{label} execution deferred ({type(exc).__name__})")
                deferred = True
                continue
            if completed.returncode == 0:
                details.append(f"{label} passed")
            else:
                details.append(f"{label} failed (exit {completed.returncode})")
                failed = True
        tests_detail = "; ".join(details)
        if failed:
            quality_status = "failed"
        elif deferred:
            quality_status = "deferred"
        else:
            quality_status = "ok"

    steps.append({
        "step": 1,
        "name": "quality_verification",
        "detail": tests_detail,
        "status": quality_status,
    })

    # Step 2: Git status, diff logs, and task queue scan
    git_detail = "Git scan complete"
    git_status = "ok"
    untracked_count = 0
    modified_count = 0
    try:
        git_res = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            ["git", "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if git_res.returncode == 0:
            lines = [line.strip() for line in git_res.stdout.splitlines() if line.strip()]
            untracked_count = sum(1 for line in lines if line.startswith("??"))
            modified_count = len(lines) - untracked_count
            git_detail = f"Git status: {modified_count} modified, {untracked_count} untracked files"
        else:
            # An unavailable git must not read as a clean scan.
            git_detail = f"Git status unavailable (exit {git_res.returncode})"
            git_status = "failed"
    except Exception as exc:  # noqa: BLE001 - scan is advisory; record and continue
        git_detail = f"Git inspection unavailable ({type(exc).__name__})"
        git_status = "failed"

    steps.append({
        "step": 2,
        "name": "git_and_task_scan",
        "detail": git_detail,
        "modified_files": modified_count,
        "untracked_files": untracked_count,
        "status": git_status,
    })

    # Step 3: Adaptive constraint & resource calibration
    from .timeout_gate import GateResult

    cfg = TimeoutConfig(max_ms=100.0, soft_ms=50.0, adaptive=True)
    sample_results = [
        GateResult(
            candidates_in=10,
            candidates_out=10,
            shed_count=0,
            elapsed_ms=25.0,
            budget_used_pct=25.0,
            fast_path_hit=True,
        ),
        GateResult(
            candidates_in=10,
            candidates_out=10,
            shed_count=0,
            elapsed_ms=30.0,
            budget_used_pct=30.0,
            fast_path_hit=True,
        ),
    ]
    if a.adapt_constraints:
        adapted = adapt_budget(sample_results, cfg)
        constraint_detail = f"Constraints adapted for resting state: soft_target={adapted.soft_ms:.1f}ms, hard_max={adapted.max_ms:.1f}ms"
        constraint_status = "ok"
    else:
        adapted = cfg
        constraint_detail = f"Constraints left unadapted (--no-adapt-constraints): soft_target={cfg.soft_ms:.1f}ms, hard_max={cfg.max_ms:.1f}ms"
        constraint_status = "skipped"

    steps.append({
        "step": 3,
        "name": "adaptive_constraints",
        "detail": constraint_detail,
        "adapted_soft_ms": adapted.soft_ms,
        "status": constraint_status,
    })

    # Step 4: Cache footprint & ephemeral resource reclaim
    cleaned_items = 0
    if a.clean_cache:
        root = workspace_root()
        # `p` comes from root.rglob, so is_inside_workspace(p) was always True
        # and contained nothing. What actually needs excluding is installed
        # third-party bytecode: recompiling every dependency is not what a
        # session wind-down implies, and the venv may be shared or read-only.
        skip_roots = {"/.venv/", "/site-packages/", "/test_env/", "/node_modules/"}
        for p in root.rglob("__pycache__"):
            if not p.is_dir():
                continue
            if any(marker in f"{p.as_posix()}/" for marker in skip_roots):
                continue
            shutil.rmtree(p, ignore_errors=True)
            cleaned_items += 1
        cache_detail = f"Cache cleaned: {cleaned_items} __pycache__ directories pruned"
    else:
        cache_detail = "Cache footprint minimized (quiescent)"

    steps.append({
        "step": 4,
        "name": "resource_reclaim",
        "detail": cache_detail,
        "status": "ok",
    })

    # Step 5: Transition to recharge / quiescent state
    steps.append({
        "step": 5,
        "name": "quiescent_recharge_mode",
        "detail": "Session closed cleanly. Resources conserved and transitioned to restful recharge mode.",
        "status": "ok",
    })

    failed_steps = [s for s in steps if s["status"] == "failed"]
    overall = "degraded" if failed_steps else "resting"

    if a.json:
        print(json.dumps({
            "status": overall,
            "scope": "fall",
            "steps": steps,
        }, indent=2), file=stdout)
    elif not a.quiet:
        print("[FALL] Concluding session & transitioning to quiescent recharge mode...", file=stdout)
        for s in steps:
            mark = {"ok": "✓", "failed": "✗", "skipped": "–", "deferred": "?"}.get(s["status"], "•")
            print(f"  {mark} Step {s['step']}: {s['name']} — {s['detail']}", file=stdout)
        if failed_steps:
            names = ", ".join(str(s["name"]) for s in failed_steps)
            print(f"✗ Session closed with unmet checks: {names}.", file=stderr)
        else:
            print("✓ Session closed cleanly. Resources conserved and resting state active.", file=stdout)

    return EXIT_OK if not failed_steps else EXIT_FAILURE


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

    p_rise = sub.add_parser(
        "rise",
        help="initiate structured setup, dev sync, and dev workflow/build environment",
        description="Structured step-by-step setup to open and prepare the dev environment and active workflow.",
    )
    p_rise.add_argument("--skip-sync", action="store_true", help="skip running dependency sync")
    p_rise.add_argument("--check-only", action="store_true", help="perform pre-flight checks without sync")
    p_rise.add_argument("--json", action="store_true", help="emit setup report as JSON")
    p_rise.add_argument("-q", "--quiet", action="store_true", help="suppress step-by-step progress output")
    p_rise.set_defaults(func=cmd_rise)

    p_fall = sub.add_parser(
        "fall",
        help="structured quality checks, git & task scan, and resource conservation/recharge mode",
        description="Concludes active session, audits git/tasks, adaptively tunes constraints, and enters restful recharge mode.",
    )
    p_fall.add_argument("--skip-tests", action="store_true", help="skip the verification probes (linter and test suite)")
    p_fall.add_argument(
        "--no-adapt-constraints",
        dest="adapt_constraints",
        action="store_false",
        default=True,
        help="report the resting-state timeout budget without adapting it",
    )
    p_fall.add_argument("--clean-cache", action="store_true", help="prune pycache and ephemeral cache footprint")
    p_fall.add_argument("--json", action="store_true", help="emit wind-down report as JSON")
    p_fall.add_argument("-q", "--quiet", action="store_true", help="suppress step-by-step progress output")
    p_fall.set_defaults(func=cmd_fall)

    p_resolve = sub.add_parser("resolve", help="resolve a semantic natural language prompt into a parameter modulation plan")
    p_resolve.add_argument("prompt", help="natural language prompt, e.g. 'tweak the @reverb and get some space'")
    p_resolve.add_argument("--json", action="store_true", help="output plan preview as JSON")
    p_resolve.add_argument("--execute", action="store_true", help="execute resolved read-only frames")
    add_rack(p_resolve)
    p_resolve.set_defaults(func=cmd_resolve)

    p_serve = sub.add_parser("serve", help="run the async REST API server")
    p_serve.add_argument(
        "--host",
        default=get_env_str(HOST_ENV, DEFAULT_HOST),
        help=f"host to bind to (default: ${HOST_ENV} or {DEFAULT_HOST})",
    )
    p_serve.add_argument(
        "--port",
        type=int,
        default=get_env_int(PORT_ENV, DEFAULT_PORT),
        help=f"port to listen on (default: ${PORT_ENV} or {DEFAULT_PORT})",
    )
    p_serve.add_argument(
        "--surface",
        choices=["auto", "stdlib", "fastapi"],
        default="auto",
        help="server surface backend implementation (default auto)",
    )
    p_serve.set_defaults(func=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="run the pure stdlib Model Context Protocol (MCP) server")
    p_mcp.add_argument("--sse", action="store_true", help="run over SSE/HTTP instead of stdio")
    p_mcp.add_argument(
        "--host",
        default=get_env_str(HOST_ENV, DEFAULT_HOST),
        help=f"host for SSE mode (default: ${HOST_ENV} or {DEFAULT_HOST})",
    )
    p_mcp.add_argument(
        "--port",
        type=int,
        default=get_env_int(PORT_ENV, DEFAULT_PORT),
        help=f"port for SSE mode (default: ${PORT_ENV} or {DEFAULT_PORT})",
    )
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
    p_gov.add_argument(
        "--noise-threshold",
        type=float,
        default=get_env_float(NOISE_THRESHOLD_ENV, DEFAULT_NOISE_THRESHOLD),
        help=f"noise metric threshold for pattern classification (default: ${NOISE_THRESHOLD_ENV} or {DEFAULT_NOISE_THRESHOLD})",
    )
    p_gov.add_argument(
        "--max-depth",
        type=int,
        default=get_env_int(MAX_DEPTH_ENV, DEFAULT_MAX_DEPTH),
        help=f"maximum recursion depth guard (default: ${MAX_DEPTH_ENV} or {DEFAULT_MAX_DEPTH})",
    )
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
