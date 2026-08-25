"""The executor: run reads, defer writes.

xobpm will invoke a frame only when *every* action in it is provably read-only.
A single mutating pedal defers the whole frame — never a partial execution, so a
deferred plan is always a plan that has had no effect at all.

The mutation verdict is not xobpm's opinion. It comes from the catalog that owns
the command (galvastron's ``control-json`` carries an explicit ``Mutation`` flag)
and falls back to "mutates" wherever the answer is not provably no.

Three further bounds on what can run:

* ``argv`` is always a list; nothing is ever run with ``shell=True``.
* The executable must resolve inside the workspace — and so must the module
  holding a ``python`` binding's callable. Both paths enforce it.
* ``json`` bindings are never executed. Applying a config patch is an operator
  action, and xobpm only ever emits those.
"""

from __future__ import annotations

import importlib
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict

from .board import Board, Frame
from .emit import actions_for
from .paths import is_inside_workspace, subprocess_env
from .pedal import Rack

DEFAULT_TIMEOUT = 120

# Wire-format statuses. Literal keeps the union checkable; the strings
# themselves stay stable so harvest/galvastron.py and the CLI's stdout
# continue to see the exact bytes they expect.
ActionStatus = Literal["ok", "failed", "skipped"]
FrameStatus = Literal["executed", "deferred", "failed"]


class ActionResultDict(TypedDict, total=False):
    """Wire-format shape of :meth:`ActionResult.to_dict`.

    ``total=False`` matches the existing behaviour — empty strings / None
    values are skipped, so the dict shape is open. Callers (CLI stdout,
    ``harvest/galvastron.py``) read these fields by name, so the contract
    is the keys, not the absence of any of them.
    """

    pedal: str
    kind: str
    status: str
    detail: str
    exit_code: int
    stdout: str
    stderr: str


class FrameResultDict(TypedDict, total=False):
    """Wire-format shape of :meth:`FrameResult.to_dict`."""

    frame: int
    label: str
    status: str
    reason: str
    actions: list[ActionResultDict]


class RunError(RuntimeError):
    """A frame could not be executed."""


@dataclass
class ActionResult:
    """What happened to one action."""

    pedal: str
    kind: str
    status: ActionStatus
    detail: str = ""
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""

    def to_dict(self) -> ActionResultDict:
        out: ActionResultDict = {
            "pedal": self.pedal,
            "kind": self.kind,
            "status": self.status,
        }
        if self.detail:
            out["detail"] = self.detail
        if self.exit_code is not None:
            out["exit_code"] = self.exit_code
        if self.stdout:
            out["stdout"] = self.stdout
        if self.stderr:
            out["stderr"] = self.stderr
        return out


@dataclass
class FrameResult:
    """What happened to one frame."""

    index: int
    label: str
    status: FrameStatus
    reason: str = ""
    actions: list[ActionResult] = field(default_factory=list)

    def to_dict(self) -> FrameResultDict:
        out: FrameResultDict = {
            "frame": self.index,
            "label": self.label,
            "status": self.status,
        }
        if self.reason:
            out["reason"] = self.reason
        if self.actions:
            out["actions"] = [a.to_dict() for a in self.actions]
        return out


def classify(board: Board, rack: Rack, frame: Frame) -> tuple[bool, str]:
    """Whether a frame may run, and why not if it may not.

    Unbound wins over mutating in the reason so a pedal that was never wired
    reports as ``unbound`` even though its fail-closed verdict is also
    "mutates" — the operator's fix differs (bind it vs grant read-only).
    """
    actions = actions_for(board, rack, frame)
    unbound = [a["pedal"] for a in actions if a["kind"] == "unbound"]
    if unbound:
        return False, f"unbound pedal(s): {', '.join(sorted(set(unbound)))}"
    blocking = [a["pedal"] for a in actions if a["mutates"]]
    if blocking:
        return False, f"mutating pedal(s): {', '.join(sorted(set(blocking)))}"
    return True, ""


def run_frames(
    board: Board,
    rack: Rack,
    frames: list[Frame],
    *,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[FrameResult]:
    """Execute every read-only frame; defer the rest."""
    results: list[FrameResult] = []
    for frame in frames:
        allowed, reason = classify(board, rack, frame)
        if not allowed:
            results.append(
                FrameResult(
                    index=frame.index,
                    label=frame.label(),
                    status="deferred",
                    reason=reason,
                )
            )
            continue
        results.append(_run_one(board, rack, frame, timeout=timeout))
    return results


def _run_one(board: Board, rack: Rack, frame: Frame, *, timeout: int) -> FrameResult:
    actions = actions_for(board, rack, frame)

    # env actions contribute variables to argv actions in the same frame rather
    # than doing anything themselves.
    ambient: dict[str, str] = {}
    for action in actions:
        if action["kind"] == "env":
            ambient.update(action.get("env", {}))

    results: list[ActionResult] = []
    failed = False
    for action in actions:
        if failed:
            results.append(
                ActionResult(
                    pedal=action["pedal"],
                    kind=action["kind"],
                    status="skipped",
                    detail="an earlier action in this frame failed",
                )
            )
            continue
        result = _run_action(action, ambient, timeout=timeout)
        results.append(result)
        if result.status == "failed":
            failed = True

    return FrameResult(
        index=frame.index,
        label=frame.label(),
        status="failed" if failed else "executed",
        actions=results,
    )


def _run_action(
    action: dict[str, Any], ambient: dict[str, str], *, timeout: int
) -> ActionResult:
    kind = action["kind"]
    pedal = action["pedal"]

    if kind == "env":
        return ActionResult(
            pedal=pedal,
            kind=kind,
            status="ok",
            detail=f"set {len(action.get('env', {}))} variable(s)",
        )

    if kind == "phrase":
        # Rendering is the whole action; there is nothing further to invoke.
        return ActionResult(
            pedal=pedal, kind=kind, status="ok", stdout=str(action.get("phrase", ""))
        )

    if kind == "argv":
        return _run_argv(action, ambient, timeout=timeout)

    if kind == "python":
        return _run_python(action, timeout=timeout)

    return ActionResult(
        pedal=pedal,
        kind=kind,
        status="skipped",
        detail=f"{kind} bindings are never executed",
    )


def _run_argv(
    action: dict[str, Any], ambient: dict[str, str], *, timeout: int
) -> ActionResult:
    argv: list[str] = action["argv"]
    pedal = action["pedal"]
    if not argv:
        return ActionResult(pedal=pedal, kind="argv", status="failed", detail="empty argv")

    executable = Path(argv[0])
    cwd = action.get("cwd")

    # cwd is just as powerful as the executable itself: a relative
    # argv[0] resolves against it, and the child process inherits it.
    # The executable check below assumes cwd is already inside the
    # workspace, so do this first. Audit §1, secondary gap.
    if cwd and not is_inside_workspace(Path(cwd)):
        return ActionResult(
            pedal=pedal,
            kind="argv",
            status="failed",
            detail=f"refusing to run {argv[0]!r}: cwd resolves outside the workspace",
        )

    if not executable.is_absolute() and cwd:
        executable = Path(cwd) / executable

    if not is_inside_workspace(executable):
        return ActionResult(
            pedal=pedal,
            kind="argv",
            status="failed",
            detail=f"refusing to run {argv[0]!r}: resolves outside the workspace",
        )
    if not executable.exists():
        return ActionResult(
            pedal=pedal,
            kind="argv",
            status="failed",
            detail=f"executable not found: {executable}",
        )

    env = subprocess_env(extra={**ambient, **action.get("env", {})})

    try:
        completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            [str(executable), *argv[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ActionResult(
            pedal=pedal, kind="argv", status="failed", detail=f"timed out after {timeout}s"
        )
    except OSError as exc:
        return ActionResult(pedal=pedal, kind="argv", status="failed", detail=str(exc))

    return ActionResult(
        pedal=pedal,
        kind="argv",
        status="ok" if completed.returncode == 0 else "failed",
        exit_code=completed.returncode,
        stdout=completed.stdout.strip(),
        stderr=completed.stderr.strip(),
    )


def _run_python(action: dict[str, Any], *, timeout: int = DEFAULT_TIMEOUT) -> ActionResult:
    call = action["call"]
    target: str = call["target"]
    pedal = action["pedal"]
    module_name, _, attr = target.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        return ActionResult(
            pedal=pedal, kind="python", status="failed", detail=f"cannot import {module_name}: {exc}"
        )

    # Same bound as argv: xobpm invokes nothing that lives outside the workspace.
    # A module with no __file__ is a builtin or namespace package and cannot be
    # located, so it is refused rather than assumed safe.
    module_file = getattr(module, "__file__", None)
    if module_file is None:
        return ActionResult(
            pedal=pedal,
            kind="python",
            status="failed",
            detail=f"refusing to call {target!r}: {module_name} is a built-in or namespace package with no on-disk location",
        )
    if not is_inside_workspace(Path(module_file)):
        return ActionResult(
            pedal=pedal,
            kind="python",
            status="failed",
            detail=f"refusing to call {target!r}: {module_name} resolves to {module_file}, outside the workspace",
        )

    func = getattr(module, attr, None)
    if func is None or not callable(func):
        return ActionResult(
            pedal=pedal, kind="python", status="failed", detail=f"{target} is not callable"
        )
    try:
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as _ex:
            fut = _ex.submit(func, **call["kwargs"])
            try:
                value = fut.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                return ActionResult(
                    pedal=pedal, kind="python", status="failed", detail=f"timed out after {timeout}s"
                )
    except Exception as exc:  # noqa: BLE001 - a harvested callable may raise anything
        return ActionResult(
            pedal=pedal, kind="python", status="failed", detail=f"{type(exc).__name__}: {exc}"
        )
    return ActionResult(pedal=pedal, kind="python", status="ok", stdout=str(value)[:2000])
