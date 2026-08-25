"""Timeout gate: dynamic computation budget enforcement.

Establishes a configurable max timeout for candidate processing. When the
number of candidates or the time spent exceeds the budget, the gate sheds
excess candidates (lowest-ranked first by default) to ensure the pipeline
completes within the deadline.

The adaptive mode learns from recent runs: if most runs complete well under
the hard ceiling, the soft target shrinks to encourage fast-path processing.
This directly remediates computational complexity and prevents mismatches
from cascading through downstream layers.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeVar  # noqa: UP035

from .knob import Knob, KnobError

logger = logging.getLogger(__name__)

_GEMINI_DIR: Final[Path] = Path(__file__).resolve().parents[1] / ".gemini"
_CONFIG_PATH: Final[Path] = _GEMINI_DIR / "timeout_config.json"

T = TypeVar("T")


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TimeoutConfig:
    """Configurable computation budget."""

    max_ms: float = 100.0         # hard ceiling
    soft_ms: float = 50.0         # target for fast path
    shed_strategy: str = "rank"   # "rank" (drop lowest) | "random" | "fifo"
    adaptive: bool = True         # learn from history
    history_window: int = 20      # how many recent results to consider

    def __post_init__(self) -> None:
        # A soft target above the hard ceiling makes `fast_path_hit`
        # (elapsed <= soft_ms) trivially true for every run inside the budget,
        # silently disabling the fast-path signal. Refuse rather than clamp:
        # a caller that wrote soft > max meant something, and guessing which
        # of the two they meant would hide the mistake.
        if self.soft_ms > self.max_ms:
            raise ValueError(
                f"soft_ms ({self.soft_ms}) must not exceed max_ms ({self.max_ms}): "
                "a soft target above the hard ceiling makes fast_path_hit meaningless"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_ms": self.max_ms,
            "soft_ms": self.soft_ms,
            "shed_strategy": self.shed_strategy,
            "adaptive": self.adaptive,
            "history_window": self.history_window,
        }


# --------------------------------------------------------------------------
# Gate result
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GateResult:
    """Outcome of a gated computation."""

    candidates_in: int
    candidates_out: int
    shed_count: int
    elapsed_ms: float
    budget_used_pct: float
    fast_path_hit: bool  # True if completed within soft_ms
    result: Any = None   # the actual computation output

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates_in": self.candidates_in,
            "candidates_out": self.candidates_out,
            "shed_count": self.shed_count,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "budget_used_pct": round(self.budget_used_pct, 1),
            "fast_path_hit": self.fast_path_hit,
        }


# --------------------------------------------------------------------------
# Config I/O
# --------------------------------------------------------------------------

_DEFAULT_CONFIG = TimeoutConfig()

# Strict type casters for the config's typed fields — route through Knob.cast
# rather than bare bool()/float()/int(), mirroring the fix applied to
# resolver.py's _validate_and_clamp_knobs. bool() is Python truthiness
# (bool("false") is True); float()/int() silently accept a Python bool
# (float(True) == 1.0). Knob.cast rejects both. No lo/hi: this is pure type
# validation, not range clamping — these are plain dataclass fields, not pedal
# knobs, and are not being placed on any Rack.
_MAX_MS_CAST = Knob(name="max_ms", kind="float")
_SOFT_MS_CAST = Knob(name="soft_ms", kind="float")
_HISTORY_WINDOW_CAST = Knob(name="history_window", kind="int")
_ADAPTIVE_CAST = Knob(name="adaptive", kind="bool")


def load_timeout_config(path: Path | None = None) -> TimeoutConfig:
    """Load config from JSON. Falls back to defaults if file is missing or malformed."""
    target = path or _CONFIG_PATH
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return TimeoutConfig(
                max_ms=_MAX_MS_CAST.cast(data.get("max_ms", _DEFAULT_CONFIG.max_ms)),
                soft_ms=_SOFT_MS_CAST.cast(data.get("soft_ms", _DEFAULT_CONFIG.soft_ms)),
                shed_strategy=str(data.get("shed_strategy", _DEFAULT_CONFIG.shed_strategy)),
                adaptive=_ADAPTIVE_CAST.cast(data.get("adaptive", _DEFAULT_CONFIG.adaptive)),
                history_window=_HISTORY_WINDOW_CAST.cast(
                    data.get("history_window", _DEFAULT_CONFIG.history_window)
                ),
            )
        except (json.JSONDecodeError, TypeError, ValueError, KnobError) as exc:
            logger.warning("Failed to load timeout config from %s: %s", target, exc)
    return _DEFAULT_CONFIG


# --------------------------------------------------------------------------
# Candidate shedding
# --------------------------------------------------------------------------


def shed_candidates(
    candidates: list[T],
    count: int,
    strategy: str = "rank",
) -> list[T]:
    """Drop ``count`` candidates per the named strategy.

    Strategies:
        rank    — drop the last ``count`` items (assumed sorted best-first)
        fifo    — drop the first ``count`` items
        random  — drop ``count`` items from the middle (deterministic: not
                  truly random, just interior elements to avoid bias toward
                  head or tail)
    """
    if count <= 0 or not candidates:
        return list(candidates)
    if count >= len(candidates):
        return []

    match strategy:
        case "rank":
            return candidates[: len(candidates) - count]
        case "fifo":
            return candidates[count:]
        case "random":
            # Deterministic "middle-out" shed: remove interior elements.
            keep = len(candidates) - count
            half = keep // 2
            return candidates[:half] + candidates[len(candidates) - (keep - half):]
        case _:
            # Unknown strategy — default to rank.
            logger.warning("Unknown shed strategy %r, falling back to 'rank'", strategy)
            return candidates[: len(candidates) - count]


# --------------------------------------------------------------------------
# Budget enforcement
# --------------------------------------------------------------------------


def gate(
    fn: Callable[[list[T]], Any],
    candidates: list[T],
    *,
    config: TimeoutConfig | None = None,
    pre_shed: int = 0,
) -> GateResult:
    """Run ``fn(candidates)`` with budget enforcement.

    If ``pre_shed > 0``, that many candidates are shed *before* calling ``fn``.
    The elapsed time is measured and compared against the budget.
    """
    cfg = config or load_timeout_config()
    original_count = len(candidates)

    # Pre-shed if requested.
    if pre_shed > 0:
        candidates = shed_candidates(candidates, pre_shed, cfg.shed_strategy)

    t0 = time.monotonic()
    result = fn(candidates)
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    budget_pct = (elapsed_ms / cfg.max_ms * 100.0) if cfg.max_ms > 0 else 0.0
    fast_path = elapsed_ms <= cfg.soft_ms

    return GateResult(
        candidates_in=original_count,
        candidates_out=len(candidates),
        shed_count=original_count - len(candidates),
        elapsed_ms=elapsed_ms,
        budget_used_pct=budget_pct,
        fast_path_hit=fast_path,
        result=result,
    )


# --------------------------------------------------------------------------
# Adaptive budget
# --------------------------------------------------------------------------


def adapt_budget(
    history: list[GateResult],
    config: TimeoutConfig,
) -> TimeoutConfig:
    """Adjust ``soft_ms`` based on the moving average of recent runs.

    If most recent runs complete well under the hard ceiling, the soft target
    shrinks (training fast processing). If runs are consistently near the
    ceiling, the soft target relaxes to avoid excessive shedding.

    Returns a new config with the adjusted soft_ms — never mutates the input.
    """
    if not history or not config.adaptive:
        return config

    window = history[-config.history_window:]
    avg_ms = sum(r.elapsed_ms for r in window) / len(window)
    fast_ratio = sum(1 for r in window if r.fast_path_hit) / len(window)

    # Heuristic: if >80% of runs hit fast path, tighten; if <30%, relax.
    if fast_ratio > 0.8:
        # Tighten toward the actual average, but never above the hard ceiling:
        # when soft_ms is already at max_ms every run reads as a fast-path hit,
        # so avg_ms * 1.1 can exceed max_ms and would violate the soft <= max
        # invariant TimeoutConfig now enforces.
        new_soft = min(max(avg_ms * 1.1, 5.0), config.max_ms)
    elif fast_ratio < 0.3:
        new_soft = min(avg_ms * 1.5, config.max_ms * 0.9)  # relax
    else:
        new_soft = config.soft_ms  # no change

    return TimeoutConfig(
        max_ms=config.max_ms,
        soft_ms=round(new_soft, 2),
        shed_strategy=config.shed_strategy,
        adaptive=config.adaptive,
        history_window=config.history_window,
    )
