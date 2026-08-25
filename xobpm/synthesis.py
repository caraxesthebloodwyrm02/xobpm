"""Synthesis engine: compositional feature-vector scoring.

Replaces keyword-lookup reasoning with calculation — each candidate next-action
is scored by extracting a feature vector, computing a weighted dot product with
numpy, and ranking. The weights are tunable via ``.gemini/synthesis_weights.json``
and the scoring is deterministic: same inputs always produce the same ranking.

This module sits at the same level as ``emit.py`` in the dependency graph: it
consumes ``pedal``, ``board``, and ``binding`` but never executes or mutates.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, TypedDict

import numpy as np

from .board import Board
from .pedal import Pedal, Rack

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

_GEMINI_DIR: Final[Path] = Path(__file__).resolve().parents[1] / ".gemini"
_WEIGHTS_PATH: Final[Path] = _GEMINI_DIR / "synthesis_weights.json"

# --------------------------------------------------------------------------
# Feature names (index into the vector)
# --------------------------------------------------------------------------

FEATURE_NAMES: Final[tuple[str, ...]] = (
    "safety",
    "mutation_penalty",
    "history_success",
    "history_failure",
    "popularity",
    "user_priority",
)


class FeatureVector(TypedDict, total=True):
    """Typed contract for the 6-tuple returned by :func:`extract_features`.

    Key order matches :data:`FEATURE_NAMES` so callers and :func:`score` can
    rely on positional alignment; the keys here make the shape reviewable.
    Required (``total=True``) because every key is always present in the
    feature tuple — there are no optional dimensions.
    """

    safety: float
    mutation_penalty: float
    history_success: float
    history_failure: float
    popularity: float
    user_priority: float


# --------------------------------------------------------------------------
# Dataclasses
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SynthesisWeights:
    """Tunable weight table — loaded from JSON, editable by maintainers.

    Each weight multiplies the corresponding feature in the dot product.
    Positive = attractive, negative = repulsive.
    """

    safety: float = 5.0
    mutation_penalty: float = -1.0
    history_success: float = 2.5
    history_failure: float = -2.0
    popularity: float = 1.2
    user_priority: float = 4.0
    bias: float = 0.0

    def as_vector(self) -> np.ndarray:
        """Return the weight vector in FEATURE_NAMES order."""
        return np.array(
            [
                self.safety,
                self.mutation_penalty,
                self.history_success,
                self.history_failure,
                self.popularity,
                self.user_priority,
            ],
            dtype=np.float64,
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "safety": self.safety,
            "mutation_penalty": self.mutation_penalty,
            "history_success": self.history_success,
            "history_failure": self.history_failure,
            "popularity": self.popularity,
            "user_priority": self.user_priority,
            "bias": self.bias,
        }


@dataclass(frozen=True, slots=True)
class Feature:
    """One dimension of a candidate's score vector."""

    name: str
    value: float  # normalised 0.0 – 1.0
    source: str  # provenance: "safety", "history", etc.


@dataclass(frozen=True, slots=True)
class Candidate:
    """A scored next-token candidate."""

    pedal_name: str
    board_name: str
    features: tuple[Feature, ...]
    raw_score: float
    rank: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "pedal_name": self.pedal_name,
            "board_name": self.board_name,
            "raw_score": round(self.raw_score, 6),
            "rank": self.rank,
            "features": {f.name: round(f.value, 4) for f in self.features},
        }


@dataclass
class Stats:
    """Runtime statistics — mutable, not persisted."""

    success_count: dict[str, int] = field(default_factory=dict)
    failure_count: dict[str, int] = field(default_factory=dict)
    popularity: dict[str, int] = field(default_factory=dict)

    def record_success(self, pedal_name: str) -> None:
        self.success_count[pedal_name] = self.success_count.get(pedal_name, 0) + 1

    def record_failure(self, pedal_name: str) -> None:
        self.failure_count[pedal_name] = self.failure_count.get(pedal_name, 0) + 1

    def record_popularity(self, board_name: str, pedal_name: str) -> None:
        key = f"{board_name}:{pedal_name}"
        self.popularity[key] = self.popularity.get(key, 0) + 1


# --------------------------------------------------------------------------
# Weight I/O
# --------------------------------------------------------------------------

_DEFAULT_WEIGHTS = SynthesisWeights()


def load_weights(path: Path | None = None) -> SynthesisWeights:
    """Load weights from JSON. Falls back to defaults if file is missing."""
    target = path or _WEIGHTS_PATH
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return SynthesisWeights(
                safety=float(data.get("safety", _DEFAULT_WEIGHTS.safety)),
                mutation_penalty=float(data.get("mutation_penalty", _DEFAULT_WEIGHTS.mutation_penalty)),
                history_success=float(data.get("history_success", _DEFAULT_WEIGHTS.history_success)),
                history_failure=float(data.get("history_failure", _DEFAULT_WEIGHTS.history_failure)),
                popularity=float(data.get("popularity", _DEFAULT_WEIGHTS.popularity)),
                user_priority=float(data.get("user_priority", _DEFAULT_WEIGHTS.user_priority)),
                bias=float(data.get("bias", _DEFAULT_WEIGHTS.bias)),
            )
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning("Failed to load synthesis weights from %s: %s", target, exc)
    return _DEFAULT_WEIGHTS


# --------------------------------------------------------------------------
# Feature extraction
# --------------------------------------------------------------------------

_CAP: Final[float] = 100.0  # cap raw counts to avoid overflow


def _normalise(value: float, cap: float = _CAP) -> float:
    """Normalise a raw count to [0, 1] by capping and dividing."""
    return min(abs(value), cap) / cap


def extract_features(
    pedal: Pedal,
    board_name: str,
    stats: Stats | None = None,
) -> tuple[Feature, ...]:
    """Build the feature vector for one candidate pedal."""
    s = stats or Stats()

    # 1. Safety: 1.0 if the pedal is provably non-mutating, 0.0 otherwise.
    safety = 0.0 if pedal.effective_mutates else 1.0

    # 2. Mutation penalty: 1.0 if mutating (weight is negative, so this penalises).
    mutation = 1.0 if pedal.effective_mutates else 0.0

    # 3. Historical success (normalised).
    success = _normalise(s.success_count.get(pedal.name, 0))

    # 4. Historical failure (normalised, weight is negative).
    failure = _normalise(s.failure_count.get(pedal.name, 0))

    # 5. Board-specific popularity (normalised).
    pop_key = f"{board_name}:{pedal.name}"
    popularity = _normalise(s.popularity.get(pop_key, 0))

    # 6. User priority (from pedal source — hand = higher priority).
    priority = 1.0 if pedal.source == "hand" else 0.5

    return (
        Feature(name="safety", value=safety, source="binding"),
        Feature(name="mutation_penalty", value=mutation, source="binding"),
        Feature(name="history_success", value=success, source="stats"),
        Feature(name="history_failure", value=failure, source="stats"),
        Feature(name="popularity", value=popularity, source="stats"),
        Feature(name="user_priority", value=priority, source="pedal"),
    )


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


def score(
    features: tuple[Feature, ...],
    weights: SynthesisWeights,
) -> float:
    """Compute the weighted dot product + bias."""
    feat_vec = np.array([f.value for f in features], dtype=np.float64)
    return float(np.dot(feat_vec, weights.as_vector())) + weights.bias


def rank_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """Stable-sort candidates descending by raw_score, assign ranks."""
    # Python's sort is stable, so tied scores preserve insertion order.
    scored = sorted(candidates, key=lambda c: c.raw_score, reverse=True)
    return [
        Candidate(
            pedal_name=c.pedal_name,
            board_name=c.board_name,
            features=c.features,
            raw_score=c.raw_score,
            rank=i,
        )
        for i, c in enumerate(scored)
    ]


# --------------------------------------------------------------------------
# Top-level synthesis
# --------------------------------------------------------------------------


def synthesise(
    board: Board,
    rack: Rack,
    *,
    weights: SynthesisWeights | None = None,
    stats: Stats | None = None,
) -> list[Candidate]:
    """Extract features, score, and rank every pedal referenced by the board.

    Returns candidates sorted best-first. Pure function: no mutation, no I/O
    beyond reading the weight file on first call.
    """
    w = weights or load_weights()
    s = stats or Stats()

    raw: list[Candidate] = []
    seen: set[str] = set()
    for step in board.steps:
        if step.pedal in seen:
            continue
        seen.add(step.pedal)
        pedal = rack.get(step.pedal)
        feats = extract_features(pedal, board.name, s)
        sc = score(feats, w)
        raw.append(
            Candidate(
                pedal_name=pedal.name,
                board_name=board.name,
                features=feats,
                raw_score=sc,
                rank=0,  # placeholder, assigned by rank_candidates
            )
        )

    return rank_candidates(raw)


def softmax(scores: list[float]) -> list[float]:
    """Convert raw scores to probabilities via softmax.

    Uses numpy for numerical stability (subtract max before exp).
    """
    if not scores:
        return []
    arr = np.array(scores, dtype=np.float64)
    shifted = arr - np.max(arr)
    exps = np.exp(shifted)
    total = np.sum(exps)
    if total == 0:
        n = len(scores)
        return [1.0 / n] * n if n else []
    return (exps / total).tolist()
