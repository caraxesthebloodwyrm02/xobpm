"""Locating the workspace and the packages xobpm harvests from.

The workspace root is found by walking up from this file for a directory that
holds both ``CLAUDE.md`` and ``code/project/repo`` — the two markers that
identify this tree. A fallback branch accepts a directory that holds
``pyproject.toml`` or ``CLAUDE.md`` alone, for standalone clones.

Note:
    The ``XOBPM_WORKSPACE`` (and ``SERIES_WORKSPACE_ROOT``) env-override
    branches were removed in 2026-08-25 to close the Bypass B finding in
    ``docs/consent-hierarchy-audit-2026-08-25.md``. The env var was a
    primitive: setting it to a filesystem root made
    ``is_inside_workspace()`` return ``True`` for every path on the host.
    The walk-up is now the only resolver.

Nothing here asserts a path exists. Callers check, because the canonical volume
this workspace projects from is removable and its state changes between sessions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from .env import clean_subprocess_env

_MARKERS: Final[tuple[str, ...]] = ("CLAUDE.md", "code/project/repo")


class WorkspaceError(RuntimeError):
    """The workspace root could not be located."""


def workspace_root() -> Path:
    """Resolve the workspace root, or raise with what was tried.

    The env-override branch (XOBPM_WORKSPACE, SERIES_WORKSPACE_ROOT) was
    removed; see the module docstring. To harvest against a sibling
    package, the package must be checked out at
    ``code/project/repo/<name>`` under a root holding the markers.
    """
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
        f"(looked for {' and '.join(_MARKERS)} or for a parent holding "
        f"pyproject.toml or CLAUDE.md)"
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
