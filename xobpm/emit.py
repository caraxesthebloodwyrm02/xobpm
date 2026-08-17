"""Emitters: render resolved frames into the four idioms that already exist.

``env``   a shell block, one section per frame
``argv``  command lines, one per frame per argv-bound pedal
``json``  RFC-6902-shaped patch operations, emitted and never applied
``plan``  JSONL, one object per frame — the machine-readable batch manifest

The plan is the primary artifact. It carries the per-action mutation verdict, so
whatever consumes it can make the same execute-or-defer decision xobpm makes,
without re-deriving it.
"""

from __future__ import annotations

import json
import shlex
from typing import Any

from .binding import ArgvBinding, EnvBinding, JsonBinding, PhraseBinding, PythonBinding
from .board import Board, Frame
from .pedal import Rack


class EmitError(ValueError):
    """A board could not be rendered to the requested target."""


def actions_for(board: Board, rack: Rack, frame: Frame) -> list[dict[str, Any]]:
    """Build the action list for one frame: what each pedal would do."""
    actions: list[dict[str, Any]] = []
    for step in board.steps:
        pedal = rack.get(step.pedal)
        values = frame.values.get(pedal.name, {})
        binding = pedal.binding
        action: dict[str, Any] = {
            "pedal": pedal.name,
            "mutates": pedal.effective_mutates,
            "source": pedal.source,
            "values": values,
        }
        match binding:
            case EnvBinding():
                action["kind"] = "env"
                action["env"] = binding.render(values)
            case ArgvBinding():
                action["kind"] = "argv"
                action["argv"] = binding.render(values)
                env = binding.render_env(values)
                if env:
                    action["env"] = env
                if binding.cwd:
                    action["cwd"] = binding.cwd
            case JsonBinding():
                action["kind"] = "json"
                action["path"] = binding.path
                action["patch"] = binding.render(values)
            case PhraseBinding():
                action["kind"] = "phrase"
                action["phrase"] = binding.render(values)
                if binding.dialect:
                    action["dialect"] = binding.dialect
            case PythonBinding():
                action["kind"] = "python"
                action["call"] = binding.render(values)
            case None:
                action["kind"] = "unbound"
            case _:
                raise EmitError(f"pedal {pedal.name!r}: unrecognised binding")
        actions.append(action)
    return actions


def emit_plan(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """JSONL, one object per frame."""
    lines: list[str] = []
    for frame in frames:
        actions = actions_for(board, rack, frame)
        lines.append(
            json.dumps(
                {
                    "board": board.name,
                    "chain": board.render_chain(),
                    "frame": frame.index,
                    "label": frame.label(),
                    "axes": frame.axes,
                    "mutates": any(a["mutates"] for a in actions),
                    "actions": actions,
                },
                sort_keys=True,
            )
        )
    return "\n".join(lines) + ("\n" if lines else "")


def emit_env(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """A shell block per frame. Values are shell-quoted."""
    out: list[str] = []
    multi = len(frames) > 1
    for frame in frames:
        pairs: dict[str, str] = {}
        for action in actions_for(board, rack, frame):
            if action["kind"] in {"env", "argv"}:
                pairs.update(action.get("env", {}))
        if not pairs:
            continue
        if multi:
            out.append(f"# {frame.label()}")
        for key, value in pairs.items():
            out.append(f"export {key}={shlex.quote(value)}")
        if multi:
            out.append("")
    if not out:
        raise EmitError(
            f"board {board.name!r} has no env-bound pedals; nothing to emit for target 'env'"
        )
    return "\n".join(out).rstrip() + "\n"


def emit_argv(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """One shell-quoted command line per frame per argv-bound pedal."""
    out: list[str] = []
    multi = len(frames) > 1
    for frame in frames:
        lines: list[str] = []
        for action in actions_for(board, rack, frame):
            if action["kind"] != "argv":
                continue
            prefix = "".join(
                f"{k}={shlex.quote(v)} " for k, v in sorted(action.get("env", {}).items())
            )
            lines.append(prefix + shlex.join(action["argv"]))
        if not lines:
            continue
        if multi:
            out.append(f"# {frame.label()}")
        out.extend(lines)
    if not out:
        raise EmitError(
            f"board {board.name!r} has no argv-bound pedals; nothing to emit for target 'argv'"
        )
    return "\n".join(out) + "\n"


def emit_json(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """Patch operations grouped by target file, one document per frame."""
    documents: list[dict[str, Any]] = []
    for frame in frames:
        patches: dict[str, list[dict[str, Any]]] = {}
        for action in actions_for(board, rack, frame):
            if action["kind"] != "json":
                continue
            patches.setdefault(action["path"], []).extend(action["patch"])
        if patches:
            documents.append(
                {"frame": frame.index, "label": frame.label(), "patches": patches}
            )
    if not documents:
        raise EmitError(
            f"board {board.name!r} has no json-bound pedals; nothing to emit for target 'json'"
        )
    return json.dumps(documents, indent=2, sort_keys=True) + "\n"


def emit_phrase(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """Rendered phrases, one line per frame.

    For a board of mangrove pedals this emits that package's own phase syntax —
    ``scale:1.5`` — joined by ``/`` when a frame holds several. The result is
    directly consumable by mangrove's dispatcher, which is the point.
    """
    out: list[str] = []
    for frame in frames:
        phrases = [
            action["phrase"]
            for action in actions_for(board, rack, frame)
            if action["kind"] == "phrase"
        ]
        if phrases:
            out.append("/".join(phrases))
    if not out:
        raise EmitError(
            f"board {board.name!r} has no phrase-bound pedals; nothing to emit for target 'phrase'"
        )
    return "\n".join(out) + "\n"


def emit_easyeffects(board: Board, rack: Rack, frames: list[Frame]) -> str:
    """Renders resolved frames into standard EasyEffects JSON output presets."""
    from .dsp_adapter import EasyEffectsPresetGenerator

    return EasyEffectsPresetGenerator.emit_presets(board, rack, frames)


EMITTERS = {
    "plan": emit_plan,
    "env": emit_env,
    "argv": emit_argv,
    "json": emit_json,
    "phrase": emit_phrase,
    "easyeffects": emit_easyeffects,
}


def emit(target: str, board: Board, rack: Rack, frames: list[Frame]) -> str:
    if target not in EMITTERS:
        raise EmitError(f"unknown target {target!r} (want one of {sorted(EMITTERS)})")
    return EMITTERS[target](board, rack, frames)
