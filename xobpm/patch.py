"""Storage: rigs, boards and racks on disk.

The split is by author, not by taste:

* **Rigs and boards are TOML.** An operator writes these by hand, they are small,
  and comments matter. Read with stdlib ``tomllib``; written back with a narrow
  emitter that only has to handle this schema.
* **Racks are JSON.** ``xobpm scan`` generates them, they run to hundreds of
  knobs, and nobody hand-edits one. ``json`` round-trips them exactly.

A *rig* is a named set of boards — the batch unit. ``xobpm plan --rig`` resolves
every board in it.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .board import DEFAULT_MAX_FRAMES, Board
from .pedal import Rack


class PatchError(ValueError):
    """A rig, board or rack could not be read or written."""


@dataclass
class Rig:
    """A named set of boards, resolved together as one batch."""

    name: str
    boards: tuple[Board, ...] = ()
    doc: str = ""

    def __len__(self) -> int:
        return len(self.boards)

    def __iter__(self):
        return iter(self.boards)

    def __contains__(self, name: str) -> bool:
        return name in self.names()

    def get_board(self, name: str) -> Board:
        return self.board(name)

    def board(self, name: str) -> Board:
        for board in self.boards:
            if board.name == name:
                return board
        available = ", ".join(b.name for b in self.boards) or "none"
        raise PatchError(f"rig {self.name!r} has no board {name!r} (has: {available})")

    def names(self) -> list[str]:
        return [b.name for b in self.boards]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"rig": self.name}
        if self.doc:
            out["doc"] = self.doc
        out["board"] = [b.to_dict() for b in self.boards]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rig:
        raw_boards = data.get("board", [])
        if isinstance(raw_boards, dict):
            raw_boards = [raw_boards]
        if not raw_boards:
            raise PatchError("rig contains no [[board]] entries")
        return cls(
            name=data.get("rig", "rig"),
            doc=data.get("doc", ""),
            boards=tuple(Board.from_dict(entry) for entry in raw_boards),
        )


def load_rig(path: str | Path) -> Rig:
    """Read a rig from a TOML file."""
    p = Path(path)
    try:
        with p.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise PatchError(f"no such rig file: {p}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise PatchError(f"{p}: malformed TOML: {exc}") from exc
    try:
        return Rig.from_dict(data)
    except (PatchError, ValueError) as exc:
        raise PatchError(f"{p}: {exc}") from exc


def save_rig(rig: Rig, path: str | Path) -> None:
    """Write a rig to a TOML file."""
    Path(path).write_text(render_rig_toml(rig), encoding="utf-8")


def render_rig_toml(rig: Rig) -> str:
    """Emit a rig as TOML.

    Deliberately narrow: this schema is strings, ints and an array of tables.
    A general TOML writer would be a dependency, and xobpm carries none.
    """
    lines = [f"rig = {_toml_str(rig.name)}"]
    if rig.doc:
        lines.append(f"doc = {_toml_str(rig.doc)}")
    for board in rig.boards:
        lines.append("")
        lines.append("[[board]]")
        lines.append(f"name = {_toml_str(board.name)}")
        lines.append(f"chain = {_toml_str(board.render_chain())}")
        if board.doc:
            lines.append(f"doc = {_toml_str(board.doc)}")
        if board.max_frames != DEFAULT_MAX_FRAMES:
            lines.append(f"max_frames = {board.max_frames}")
    return "\n".join(lines) + "\n"


def _toml_str(value: str) -> str:
    """Quote a string for TOML using basic-string escapes."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def load_rack(path: str | Path) -> Rack:
    """Read a rack from a JSON file."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PatchError(f"no such rack file: {p}") from exc
    except json.JSONDecodeError as exc:
        raise PatchError(f"{p}: malformed JSON: {exc}") from exc
    try:
        return Rack.from_dict(data)
    except ValueError as exc:
        raise PatchError(f"{p}: {exc}") from exc


def save_rack(rack: Rack, path: str | Path) -> None:
    """Write a rack to a JSON file, key-sorted for stable diffs."""
    payload = json.dumps(rack.to_dict(), indent=2, sort_keys=True)
    Path(path).write_text(payload + "\n", encoding="utf-8")
