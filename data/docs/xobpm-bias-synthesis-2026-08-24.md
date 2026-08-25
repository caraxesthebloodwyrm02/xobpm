# xobpm — bias & synthesis characterization

> Cycle 3 deliverable. Date 2026-08-24.
> Scope: `xobpm/bias.py`, `xobpm/synthesis.py`.
> Source of truth: the source files, not this doc. The doc records measured behaviour.

## Why this doc exists

The synthesis module ranks candidate pedals by a weighted dot product over a
6-tuple of typed features. The bias module post-adjusts the ranked scores
based on a directional signal (`push`, `halt`, or `balance`). Together they
form the "why" layer in the iterative-discipline framework: given a feature
view of every candidate and a directional intent, they produce a single
ordering and a single per-candidate biased score.

This doc captures the contract so a future reader does not have to re-derive
it from the source.

## Bias direction table

| Function            | Operation                  | Default          | Effect on score              |
|---------------------|----------------------------|------------------|------------------------------|
| `push_bias(score)`  | Multiplicative amplifier   | `factor = 1.2`   | `score * 1.2` (lifted)       |
| `halt_bias(score)`  | Additive penalty           | `penalty = -0.5` | `score + (-0.5)` (dropped)   |
| `balance_criterion` | Pick the closer one        | `tolerance = 0.10` | whichever of push/halt deviates less from `original_score` (≤ ±10 %); if neither does, picks the *less* deviating one and sets `balanced = False`. |

`balance_criterion` returns a `BalanceResult` (frozen dataclass):

```
original: float        # the input score
adjusted: float        # the chosen push/halt score
balanced: bool         # True iff the chosen score stayed within ±tolerance
```

The decision tree (paraphrased):

1. `dev_push = |pushed - original| / max(original, 1.0)`
2. `dev_halt = |halted - original| / max(original, 1.0)`
3. If `dev_push <= tolerance` AND `dev_push <= dev_halt` → return `pushed, balanced=True`
4. Else if `dev_halt <= tolerance` → return `halted, balanced=True`
5. Else → return whichever of `pushed`/`halted` has the smaller deviation, `balanced=False`

Determinism: pure, no random, no time, no env. No xobpm-internal imports.

## Score formula (synthesis)

The score is a weighted dot product of the 6-element feature vector plus an
additive bias term.

```
score(features, weights) = float(np.dot(feat_vec, weights.as_vector())) + weights.bias
```

`feat_vec` is built positionally: `[f.value for f in features]`. **The order
is `FEATURE_NAMES` order** — `safety, mutation_penalty, history_success,
history_failure, popularity, user_priority`. `score` does not look up the
keys; it relies on positional alignment. `SynthesisWeights.as_vector()`
returns a numpy array in the same order, so the dot product multiplies each
feature with the weight that corresponds to its name.

Higher score = better candidate (used as the `reverse=True` sort key by
`rank_candidates`). There is no "urgency" framing; weights are signed
utility coefficients (positive = attractive, negative = repulsive per the
`SynthesisWeights` docstring). `bias` is an additive offset applied
*before* ranking.

## Feature breakdown

`extract_features(pedal, board_name, stats)` returns a 6-tuple of `Feature`
frozen dataclasses in `FEATURE_NAMES` order. Each `Feature` is `(name,
value, source)` where `source` is a provenance string ("binding", "stats",
or "pedal").

| Name               | Value range | Source    | Semantics |
|--------------------|-------------|-----------|-----------|
| `safety`           | 0.0 or 1.0  | `binding` | `1.0` if `pedal.effective_mutates` is False, else `0.0` |
| `mutation_penalty` | 0.0 or 1.0  | `binding` | `1.0` if `pedal.effective_mutates` is True, else `0.0`. Weight is negative, so this penalises mutating pedals |
| `history_success`  | 0.0–1.0     | `stats`   | `_normalise(stats.success_count.get(pedal.name, 0))` |
| `history_failure`  | 0.0–1.0     | `stats`   | `_normalise(stats.failure_count.get(pedal.name, 0))` |
| `popularity`       | 0.0–1.0     | `stats`   | `_normalise(stats.popularity.get(f"{board_name}:{pedal.name}", 0))` |
| `user_priority`    | 0.5 or 1.0  | `pedal`   | `1.0` if `pedal.source == "hand"`, else `0.5` |

`_normalise(x) = min(abs(x), 100) / 100`, so values are clamped at the
100-count cap and linearly scaled to `[0, 1]`. Negative counts become
positive via `abs(...)` — by design, a long history of failures
contributes the same way as a long history of successes, but the **weight**
`history_failure` is negative (`-2.0` by default), so the dot product
penalises them.

## Typed contract: `FeatureVector`

`xobpm.synthesis.FeatureVector` (TypedDict, `total=True`) is the typed
shape of the feature tuple. Key order matches `FEATURE_NAMES`; every key
is required.

```python
class FeatureVector(TypedDict, total=True):
    safety: float
    mutation_penalty: float
    history_success: float
    history_failure: float
    popularity: float
    user_priority: float
```

`tests/test_synthesis.py::test_feature_vector_matches_feature_names`
asserts the keys equal `FEATURE_NAMES` in order. `test_extract_features_keys_match_feature_vector`
asserts that `extract_features` populates exactly those keys — no more, no
less — for a known pedal.

The TypedDict is **advisory at the runtime layer**: `score(...)` still does
a positional dot product, not a dict lookup. The TypedDict exists so:

1. Reviewers can see the shape at a glance without reading `extract_features`.
2. Any future reordering of `FEATURE_NAMES` must also update `FeatureVector`,
   making the change explicit and reviewable.
3. `from xobpm.synthesis import FeatureVector` is a documented public
   symbol; downstream code (e.g. `xobpm/spatial.py`) can refer to it as the
   canonical name for the shape.

## Determinism contract

- `extract_features` — pure with respect to `(Pedal, str, Stats | None)`. No time, no random, no env, no uuid. Deterministic for fixed inputs.
- `score`, `rank_candidates`, `softmax`, `push_bias`, `halt_bias`, `balance_criterion` — all pure.
- `load_weights` — reads `.gemini/synthesis_weights.json` from disk; deterministic per filesystem state. Falls back to `_DEFAULT_WEIGHTS = SynthesisWeights()` if the file is missing or malformed.
- `synthesise` — pure except for the optional disk read inside `load_weights()`.

## Module relationships

- `xobpm/synthesis.py` imports `numpy`, `json`, `logging`, and (intra-xobpm) `.board.Board`, `.pedal.{Pedal, Rack}`.
- `xobpm/bias.py` imports only stdlib (no xobpm-internal imports, despite the docstring mentioning `SynthesisWeights`).
- `xobpm/resolver.py` (lines 320–380) consumes both: `extract_features` is called with `board_name="intent_plan"` (hard-coded); `score` and `rank_candidates` are called directly; `push_bias` / `halt_bias` / `balance_criterion` are applied per-candidate based on `overall_direction`. Bias defaults are never overridden.
- `xobpm/spatial.py` imports `Candidate` from `xobpm.synthesis` for type annotation only; it does not call `score`/`rank_candidates`.

## Tests

- `tests/test_synthesis.py` — 16 tests (after Cycle 3). Covers weights, feature extraction, scoring (including a hand-verified dot product), ranking (ordering + stable sort), end-to-end `synthesise`, `softmax` (sums-to-one, uniform, empty), and the new `FeatureVector` shape.
- `tests/test_bias.py` — does not exist. The bias module is currently covered only indirectly via the resolver tests in `tests/test_resolver.py`.

## Gaps (out of scope for this cycle)

1. `bias.py` has no direct tests. Probably worth adding in a future cycle (parametrised: each default, edge cases at `original_score == 0`, `tolerance` boundaries).
2. `FeatureVector` is advisory — the runtime `score` is still positional. A future cycle could change `score` to accept a `FeatureVector` dict (with explicit key-to-weight lookup) at the cost of breaking the existing positional alignment. This is an operator decision.
3. `board_name` in the resolver's `extract_features` call is hard-coded to `"intent_plan"` (resolver.py:306). Other call sites use the real board name. Mismatch is harmless because `popularity` is a stats-key lookup, but worth noting.

These are recorded for the operator, not for the agent to fix without consent.
