"""Tests for xobpm.synthesis — feature-vector scoring engine."""

from __future__ import annotations

import numpy as np

from xobpm.automation import build_automation_rack
from xobpm.board import Board
from xobpm.synthesis import (
    FEATURE_NAMES,
    Candidate,
    Feature,
    FeatureVector,
    Stats,
    SynthesisWeights,
    extract_features,
    load_weights,
    rank_candidates,
    score,
    softmax,
    synthesise,
)

# ---------------------------------------------------------------------------
# Weights
# ---------------------------------------------------------------------------


def test_default_weights():
    w = SynthesisWeights()
    assert w.safety == 5.0
    assert w.mutation_penalty == -1.0
    assert w.bias == 0.0


def test_weights_as_vector():
    w = SynthesisWeights()
    v = w.as_vector()
    assert isinstance(v, np.ndarray)
    assert v.shape == (6,)
    assert v[0] == w.safety


def test_weights_to_dict_round_trip():
    w = SynthesisWeights()
    d = w.to_dict()
    assert d["safety"] == w.safety
    assert set(d.keys()) == {
        "safety", "mutation_penalty", "history_success",
        "history_failure", "popularity", "user_priority", "bias",
    }


def test_load_weights_defaults_when_missing(tmp_path):
    w = load_weights(tmp_path / "nonexistent.json")
    assert w == SynthesisWeights()


def test_load_weights_from_json(tmp_path):
    p = tmp_path / "weights.json"
    p.write_text('{"safety": 10.0, "bias": 0.5}')
    w = load_weights(p)
    assert w.safety == 10.0
    assert w.bias == 0.5
    assert w.mutation_penalty == -1.0  # default


def test_load_weights_bad_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("not json at all")
    w = load_weights(p)
    assert w == SynthesisWeights()


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------


def test_extract_features_non_mutating():
    rack = build_automation_rack()
    pedal = rack["reverb_shimmer"]
    features = extract_features(pedal, "test_board")
    assert len(features) == 6
    # reverb_shimmer is non-mutating → safety=1.0, mutation_penalty=0.0
    by_name = {f.name: f for f in features}
    assert by_name["safety"].value == 1.0
    assert by_name["mutation_penalty"].value == 0.0


def test_extract_features_with_stats():
    rack = build_automation_rack()
    pedal = rack["reverb_shimmer"]
    stats = Stats()
    stats.record_success("reverb_shimmer")
    stats.record_success("reverb_shimmer")
    features = extract_features(pedal, "test_board", stats)
    by_name = {f.name: f for f in features}
    assert by_name["history_success"].value > 0.0


def test_feature_vector_matches_feature_names():
    """FeatureVector keys must equal FEATURE_NAMES, in the same order."""
    keys = list(FeatureVector.__annotations__.keys())
    assert keys == list(FEATURE_NAMES)
    assert len(keys) == 6


def test_extract_features_keys_match_feature_vector():
    """extract_features must populate every FeatureVector key, no more, no less."""
    rack = build_automation_rack()
    pedal = rack["reverb_shimmer"]
    features = extract_features(pedal, "test_board")
    observed = {f.name for f in features}
    expected = set(FeatureVector.__annotations__.keys())
    assert observed == expected
    assert len(features) == len(FeatureVector.__annotations__)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def test_score_calculation():
    features = (
        Feature(name="safety", value=1.0, source="binding"),
        Feature(name="mutation_penalty", value=0.0, source="binding"),
        Feature(name="history_success", value=0.5, source="stats"),
        Feature(name="history_failure", value=0.0, source="stats"),
        Feature(name="popularity", value=0.3, source="stats"),
        Feature(name="user_priority", value=1.0, source="pedal"),
    )
    w = SynthesisWeights()
    s = score(features, w)
    # Manually: 1*5 + 0*(-1) + 0.5*2.5 + 0*(-2) + 0.3*1.2 + 1*4 + 0 = 10.61
    assert abs(s - 10.61) < 0.01


def test_score_with_bias():
    features = tuple(Feature(name=n, value=0.0, source="x") for n in
                     ["safety", "mutation_penalty", "history_success",
                      "history_failure", "popularity", "user_priority"])
    w = SynthesisWeights(bias=3.14)
    s = score(features, w)
    assert abs(s - 3.14) < 0.01


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------


def test_rank_candidates_ordering():
    candidates = [
        Candidate(pedal_name="a", board_name="b", features=(), raw_score=1.0, rank=0),
        Candidate(pedal_name="b", board_name="b", features=(), raw_score=3.0, rank=0),
        Candidate(pedal_name="c", board_name="b", features=(), raw_score=2.0, rank=0),
    ]
    ranked = rank_candidates(candidates)
    assert ranked[0].pedal_name == "b"
    assert ranked[1].pedal_name == "c"
    assert ranked[2].pedal_name == "a"
    assert ranked[0].rank == 0
    assert ranked[2].rank == 2


def test_rank_candidates_stable_sort():
    """Tied scores should preserve insertion order."""
    candidates = [
        Candidate(pedal_name="first", board_name="b", features=(), raw_score=5.0, rank=0),
        Candidate(pedal_name="second", board_name="b", features=(), raw_score=5.0, rank=0),
    ]
    ranked = rank_candidates(candidates)
    assert ranked[0].pedal_name == "first"
    assert ranked[1].pedal_name == "second"


# ---------------------------------------------------------------------------
# Synthesise (end-to-end)
# ---------------------------------------------------------------------------


def test_synthesise_returns_candidates():
    rack = build_automation_rack()
    board = Board.from_chain("test", "reverb_shimmer:wet_dry=0.5/spatial:radius=2000")
    candidates = synthesise(board, rack)
    assert len(candidates) > 0
    # Should be ranked (first has rank 0)
    assert candidates[0].rank == 0


def test_synthesise_all_non_mutating():
    rack = build_automation_rack()
    board = Board.from_chain("test", "reverb_shimmer:wet_dry=0.5")
    candidates = synthesise(board, rack)
    for c in candidates:
        by_name = {f.name: f for f in c.features}
        assert by_name["safety"].value == 1.0


def test_candidate_to_dict():
    c = Candidate(
        pedal_name="reverb_shimmer", board_name="test",
        features=(Feature(name="safety", value=1.0, source="binding"),),
        raw_score=5.0, rank=0,
    )
    d = c.to_dict()
    assert d["pedal_name"] == "reverb_shimmer"
    assert d["rank"] == 0


# ---------------------------------------------------------------------------
# Softmax
# ---------------------------------------------------------------------------


def test_softmax_sums_to_one():
    probs = softmax([1.0, 2.0, 3.0])
    assert abs(sum(probs) - 1.0) < 1e-6


def test_softmax_uniform():
    probs = softmax([0.0, 0.0, 0.0])
    assert all(abs(p - 1 / 3) < 1e-6 for p in probs)


def test_softmax_empty():
    probs = softmax([])
    assert probs == []
