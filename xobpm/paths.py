"""Locating the workspace and the packages xobpm harvests from.

The workspace root is found by walking up from this file for a directory that
holds both ``CLAUDE.md`` and ``code/project/repo`` — the two markers that
identify this tree. ``XOBPM_WORKSPACE`` overrides the search.

Nothing here asserts a path exists. Callers check, because the canonical volume
this workspace projects from is removable and its state changes between sessions.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from .env import WORKSPACE_ENV, clean_subprocess_env

_MARKERS: Final[tuple[str, ...]] = ("CLAUDE.md", "code/project/repo")


class WorkspaceError(RuntimeError):
    """The workspace root could not be located."""


def workspace_root() -> Path:
    """Resolve the workspace root, or raise with what was tried."""
    for env_name in (WORKSPACE_ENV, "SERIES_WORKSPACE_ROOT"):
        override = os.environ.get(env_name)
        if override:
            root = Path(override).expanduser().resolve()
            if not root.is_dir():
                raise WorkspaceError(f"{env_name}={override} is not a directory")
            return root

    here = Path(__file__).resolve()
    for candidate in here.parents:
        if all((candidate / marker).exists() for marker in _MARKERS):
            return candidate

    # Fallback for standalone clones where code/project/repo parent structure is absent
    for candidate in here.parents:
        if (candidate / "pyproject.toml").exists() or (candidate / "CLAUDE.md").exists():
            return candidate

    raise WorkspaceError(
        f"could not locate the workspace root above {here} "
        f"(looked for {' and '.join(_MARKERS)}); set {WORKSPACE_ENV} to point at it"
    )


def repo(name: str) -> Path:
    """Path to a package under ``code/project/repo/``."""
    return workspace_root() / "code" / "project" / "repo" / name


def galvastron_root() -> Path:
    return repo("galvastron")


def mangrove_root() -> Path:
    return repo("mangrove")


def mangrove_python() -> Path:
    """mangrove's own interpreter.

    Harvest shells out to this rather than importing mangrove in-process: the
    package puts ``mangrove_platform/`` on ``sys.path``, so an in-process import
    of ``mcp`` would resolve to mangrove's local package instead of the installed
    distribution. A subprocess keeps that contained.
    """
    return mangrove_root() / ".venv" / "bin" / "python"


def subprocess_env(*, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a clean environment dict for subprocess calls.

    Standard pattern: copy the current environment, strip ``VIRTUAL_ENV`` so
    that child processes (``uv``, other packages' interpreters) do not inherit
    a venv that is not theirs, and merge any caller-supplied overrides.
    """
    return clean_subprocess_env(extra=extra)


def is_inside_workspace(path: Path) -> bool:
    """Whether ``path`` resolves inside the workspace.

    Used to bound what the executor is willing to invoke.
    """
    try:
        root = workspace_root()
    except WorkspaceError:
        return False
    try:
        path.resolve().relative_to(root)
    except ValueError:
        return False
    return True
