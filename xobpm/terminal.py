"""Terminal constraints & bounds — JSON-driven guardrails for the execution terminal.

Loads `.gemini/terminal_constraints.json` (or an explicit path) and validates
every field through :class:`~xobpm.knob.Knob` casts so a malformed JSON value
cannot silently become a degenerate bound (e.g. ``bool("false")==True`` or
``float(True)==1.0``).

The JSON is the single source of truth for the terminal's resource bounds;
:class:`ApiGuardrailConfig` and :class:`TimeoutConfig` both delegate to it
when a terminal-scoped value is needed.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from .knob import Knob, KnobError

logger = logging.getLogger(__name__)

_TERMINAL_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[1] / ".gemini" / "terminal_constraints.json"


@dataclass(frozen=True, slots=True)
class TerminalConstraints:
    """Validated terminal bounds loaded from JSON."""

    terminal_width: int = 120
    terminal_height: int = 40
    max_payload_bytes: int = 1_048_576
    max_records: int = 25_000
    max_chain_length: int = 1_000
    max_chain_steps: int = 32
    max_frames: int = 512
    rate_limit_rpm: int = 240
    rate_limit_window_sec: float = 60.0
    max_bpm: float = 300.0
    min_bpm: float = 20.0
    max_tail_s: float = 30.0
    max_lead_bias: float = 0.5
    max_radius_m: float = 15000.0
    core_boundary_m: float = 500.0
    peripheral_boundary_m: float = 15000.0
    boundary_safety_margin: float = 0.85
    shed_strategy: str = "rank"
    adaptive: bool = True
    history_window: int = 20

    def to_dict(self) -> dict[str, Any]:
        return {
            "terminal_width": self.terminal_width,
            "terminal_height": self.terminal_height,
            "max_payload_bytes": self.max_payload_bytes,
            "max_records": self.max_records,
            "max_chain_length": self.max_chain_length,
            "max_chain_steps": self.max_chain_steps,
            "max_frames": self.max_frames,
            "rate_limit_rpm": self.rate_limit_rpm,
            "rate_limit_window_sec": self.rate_limit_window_sec,
            "max_bpm": self.max_bpm,
            "min_bpm": self.min_bpm,
            "max_tail_s": self.max_tail_s,
            "max_lead_bias": self.max_lead_bias,
            "max_radius_m": self.max_radius_m,
            "core_boundary_m": self.core_boundary_m,
            "peripheral_boundary_m": self.peripheral_boundary_m,
            "boundary_safety_margin": self.boundary_safety_margin,
            "shed_strategy": self.shed_strategy,
            "adaptive": self.adaptive,
            "history_window": self.history_window,
        }


_DEFAULT = TerminalConstraints()

# Strict casters — Knob.cast rejects bool→numeric and truthiness traps
_W = Knob(name="terminal_width", kind="int")
_H = Knob(name="terminal_height", kind="int")
_PAYLOAD = Knob(name="max_payload_bytes", kind="int")
_RECORDS = Knob(name="max_records", kind="int")
_CHAIN_LEN = Knob(name="max_chain_length", kind="int")
_CHAIN_STEPS = Knob(name="max_chain_steps", kind="int")
_FRAMES = Knob(name="max_frames", kind="int")
_RPM = Knob(name="rate_limit_rpm", kind="int")
_WINDOW = Knob(name="rate_limit_window_sec", kind="float")
_MAX_BPM = Knob(name="max_bpm", kind="float")
_MIN_BPM = Knob(name="min_bpm", kind="float")
_TAIL = Knob(name="max_tail_s", kind="float")
_BIAS = Knob(name="max_lead_bias", kind="float")
_RADIUS = Knob(name="max_radius_m", kind="float")
_CORE = Knob(name="core_boundary_m", kind="float")
_PERIPH = Knob(name="peripheral_boundary_m", kind="float")
_MARGIN = Knob(name="boundary_safety_margin", kind="float")
_HISTORY = Knob(name="history_window", kind="int")
_ADAPTIVE = Knob(name="adaptive", kind="bool")


def load_terminal_constraints(path: Path | None = None) -> TerminalConstraints:
    """Load terminal bounds from JSON; fall back to defaults on missing/malformed file."""
    target = path or _TERMINAL_CONFIG_PATH
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return TerminalConstraints(
                terminal_width=_W.cast(data.get("terminal_width", _DEFAULT.terminal_width)),
                terminal_height=_H.cast(data.get("terminal_height", _DEFAULT.terminal_height)),
                max_payload_bytes=_PAYLOAD.cast(data.get("max_payload_bytes", _DEFAULT.max_payload_bytes)),
                max_records=_RECORDS.cast(data.get("max_records", _DEFAULT.max_records)),
                max_chain_length=_CHAIN_LEN.cast(data.get("max_chain_length", _DEFAULT.max_chain_length)),
                max_chain_steps=_CHAIN_STEPS.cast(data.get("max_chain_steps", _DEFAULT.max_chain_steps)),
                max_frames=_FRAMES.cast(data.get("max_frames", _DEFAULT.max_frames)),
                rate_limit_rpm=_RPM.cast(data.get("rate_limit_rpm", _DEFAULT.rate_limit_rpm)),
                rate_limit_window_sec=_WINDOW.cast(data.get("rate_limit_window_sec", _DEFAULT.rate_limit_window_sec)),
                max_bpm=_MAX_BPM.cast(data.get("max_bpm", _DEFAULT.max_bpm)),
                min_bpm=_MIN_BPM.cast(data.get("min_bpm", _DEFAULT.min_bpm)),
                max_tail_s=_TAIL.cast(data.get("max_tail_s", _DEFAULT.max_tail_s)),
                max_lead_bias=_BIAS.cast(data.get("max_lead_bias", _DEFAULT.max_lead_bias)),
                max_radius_m=_RADIUS.cast(data.get("max_radius_m", _DEFAULT.max_radius_m)),
                core_boundary_m=_CORE.cast(data.get("core_boundary_m", _DEFAULT.core_boundary_m)),
                peripheral_boundary_m=_PERIPH.cast(data.get("peripheral_boundary_m", _DEFAULT.peripheral_boundary_m)),
                boundary_safety_margin=_MARGIN.cast(data.get("boundary_safety_margin", _DEFAULT.boundary_safety_margin)),
                shed_strategy=str(data.get("shed_strategy", _DEFAULT.shed_strategy)),
                adaptive=_ADAPTIVE.cast(data.get("adaptive", _DEFAULT.adaptive)),
                history_window=_HISTORY.cast(data.get("history_window", _DEFAULT.history_window)),
            )
        except (json.JSONDecodeError, TypeError, ValueError, KnobError) as exc:
            logger.warning("Failed to load terminal constraints from %s: %s", target, exc)
    return _DEFAULT


def validate_terminal_bounds(constraints: TerminalConstraints | None = None) -> None:
    """Enforce that loaded bounds are internally consistent (min ≤ max, positive)."""
    c = constraints or load_terminal_constraints()
    if c.terminal_width <= 0 or c.terminal_height <= 0:
        raise ValueError(f"terminal dimensions must be positive: {c.terminal_width}x{c.terminal_height}")
    if c.min_bpm > c.max_bpm:
        raise ValueError(f"min_bpm {c.min_bpm} exceeds max_bpm {c.max_bpm}")
    if c.max_frames <= 0 or c.max_chain_steps <= 0:
        raise ValueError("max_frames and max_chain_steps must be positive")
    if not 0.0 <= c.max_lead_bias <= 0.5:
        raise ValueError(f"max_lead_bias {c.max_lead_bias} outside [0.0, 0.5]")
    if c.core_boundary_m <= 0 or c.peripheral_boundary_m <= c.core_boundary_m:
        raise ValueError(f"boundaries inconsistent: core {c.core_boundary_m} peripheral {c.peripheral_boundary_m}")
    if not 0.0 < c.boundary_safety_margin <= 1.0:
        raise ValueError(f"boundary_safety_margin {c.boundary_safety_margin} outside (0,1]")
    if c.max_radius_m > c.peripheral_boundary_m:
        raise ValueError(f"max_radius_m {c.max_radius_m} exceeds peripheral_boundary {c.peripheral_boundary_m}")
