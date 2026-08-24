"""Centralized environment variable configuration and typed retrieval for xobpm.

Consolidates all custom environment variables into standard naming conventions with
clear precedence: Explicit CLI Flags > Environment Variables > Hardcoded Defaults.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

# ---------------------------------------------------------------------------
# Standard XOBPM Environment Variable Names
# ---------------------------------------------------------------------------
ENV_RACK: Final[str] = "XOBPM_RACK"
ENV_WORKSPACE: Final[str] = "XOBPM_WORKSPACE"
ENV_HOST: Final[str] = "XOBPM_HOST"
ENV_PORT: Final[str] = "XOBPM_PORT"
ENV_NOISE_THRESHOLD: Final[str] = "XOBPM_NOISE_THRESHOLD"
ENV_MAX_DEPTH: Final[str] = "XOBPM_MAX_DEPTH"
ENV_SERIES_WORKSPACE: Final[str] = "SERIES_WORKSPACE_ROOT"

# ---------------------------------------------------------------------------
# Standard Defaults
# ---------------------------------------------------------------------------
DEFAULT_RACK: Final[str] = "rack.json"
DEFAULT_HOST: Final[str] = "127.0.0.1"
DEFAULT_PORT: Final[int] = 8080
DEFAULT_NOISE_THRESHOLD: Final[float] = 0.75
DEFAULT_MAX_DEPTH: Final[int] = 5

# Backward compatibility aliases
RACK_ENV = ENV_RACK
WORKSPACE_ENV = ENV_WORKSPACE
HOST_ENV = ENV_HOST
PORT_ENV = ENV_PORT
NOISE_THRESHOLD_ENV = ENV_NOISE_THRESHOLD
MAX_DEPTH_ENV = ENV_MAX_DEPTH


# ---------------------------------------------------------------------------
# Typed Retrieval Helpers
# ---------------------------------------------------------------------------
def get_env_str(name: str, default: str) -> str:
    """Retrieve string environment variable or fallback to default."""
    return os.environ.get(name, default)


def get_env_int(name: str, default: int) -> int:
    """Retrieve integer environment variable or fallback to default."""
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def get_env_float(name: str, default: float) -> float:
    """Retrieve float environment variable or fallback to default."""
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    try:
        return float(val.strip())
    except ValueError:
        return default


def get_env_path(name: str, default: Path | None = None) -> Path | None:
    """Retrieve Path environment variable or fallback to default."""
    val = os.environ.get(name)
    if val is not None and val.strip():
        return Path(val.strip())
    return default


def clean_subprocess_env(
    *,
    extra: dict[str, str] | None = None,
    strip_keys: tuple[str, ...] = ("VIRTUAL_ENV",),
) -> dict[str, str]:
    """Build a clean environment dictionary for subprocess execution.

    Strips specified keys (by default ``VIRTUAL_ENV``) to prevent virtualenv inheritance
    and applies optional caller overrides.
    """
    env = dict(os.environ)
    for key in strip_keys:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env
