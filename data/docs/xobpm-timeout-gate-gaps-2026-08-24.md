# xobpm — timeout-gate gap characterization

> Cycle 4 deliverable. Date 2026-08-24.
> Scope: `xobpm/timeout_gate.py` and its consumer `xobpm/resolver.py:320-380`.
> Source of truth: the source files, not this doc. The doc records five gaps in the
> gate as it stands today, each with what would have to change to address it.

## Why this doc exists

The timeout gate is the constraint-aware gate in the iterative-discipline framework
— it is the layer where the resolver measures elapsed time against a configured
budget and decides whether the result is a "fast path" (within `soft_ms`) or
"slow" (above `soft_ms`). The resolver at lines 320–380 consumes the gate's
return value and appends a human-readable reason string when the fast path is
missed.

Reading the gate closely surfaces five gaps between what its docstring and
module-level comments imply ("dynamic computation budget enforcement", "ensure
the pipeline completes within the deadline") and what the code actually does.
This doc records them so future sessions do not propose to "fix" the gate
without first understanding why it works the way it does today.

## What the gate actually does today

- `TimeoutConfig` (frozen, slots): `max_ms=100.0`, `soft_ms=50.0`, `shed_strategy="rank"`, `adaptive=True`, `history_window=20`.
- `gate(fn, candidates, *, config=None, pre_shed=0) -> GateResult`:
  - Optionally calls `shed_candidates(candidates, pre_shed, cfg.shed_strategy)` *before* running `fn`.
  - Measures elapsed time with `time.monotonic()` around `fn(candidates)`.
  - Computes `budget_used_pct = elapsed_ms / cfg.max_ms * 100` (or `0.0` if `cfg.max_ms <= 0`).
  - Sets `fast_path_hit = elapsed_ms <= cfg.soft_ms`.
  - Returns `GateResult` carrying the original/shed counts, elapsed time, and the inner `result`.
- `shed_candidates(candidates, count, strategy)` — drops candidates per strategy. "rank" drops tail; "fifo" drops head; "random" keeps head + tail and drops interior (deterministic, not truly random).
- `adapt_budget(history, config) -> TimeoutConfig` — a *new* `TimeoutConfig` with adjusted `soft_ms` based on the recent history. Never mutates.

`tests/test_timeout_gate.py` (17 tests) covers all of the above in isolation. **No test exercises the resolver's consumption of the gate.**

## Gap 1 — measurement only, no enforcement

**Current behaviour:** `gate(fn, candidates, ...)` measures elapsed wall-clock around `fn(candidates)` and returns the measurement. It does **not** abort, interrupt, signal, or otherwise constrain `fn` itself.

**Why it's not a bug today:** the gate's caller controls how long `fn` is allowed to run by how `fn` is constructed. In the resolver, `fn` is a closure over `_rank_and_bias` (resolver.py:328–343) that calls `rank_candidates` and a few bias arithmetic operations — these complete in microseconds, so the gate's "enforcement" is more of a stopwatch than a deadline.

**What would have to change to address it:** introduce a real enforcement mechanism. Options:
- `signal.SIGALRM` with a `signal.alarm(timeout)` wrapper around `fn`. Requires `fn` to be on the main thread and `signal` to be available (it is — stdlib). Adds a `TimeoutError`-style failure mode that `GateResult` would need to represent.
- `concurrent.futures.ThreadPoolExecutor` with `future.result(timeout=...)`. Adds a thread-pool cost and a thread-safety constraint on `fn`.
- `multiprocessing.Process` with `proc.join(timeout=...)`. Heavier; changes the call signature.

None of these are simple additions; each restructures the gate's contract.

**Operator decision needed:** yes — only the operator should decide whether to add a real enforcement mechanism, because doing so changes the failure mode of every consumer.

## Gap 2 — pre-shed only

**Current behaviour:** `gate(...)` accepts `pre_shed: int = 0`. If `pre_shed > 0`, candidates are shed *before* `fn` runs. There is no `post_shed` parameter and no mechanism for the gate to shed *after* seeing how `fn` performed.

**Why it's not a bug today:** the resolver does not need post-hoc shedding because the resolver's `fn` (rank + bias over a small candidate list) is not slow. The gate's pre-shed is a caller hint, not a runtime reaction.

**What would have to change to address it:** add a `post_shed: int | Callable[[GateResult], int] = 0` parameter; let the gate decide whether to drop more candidates based on the measured `budget_used_pct`. This would require a notion of "which candidates to drop after running" — the gate currently does not track per-candidate timing, so post-shed would have to operate on the same `pre_shed` semantics (head/tail/middle) without per-candidate information.

**Operator decision needed:** yes — depends on whether the workspace's actual workloads ever need reactive shedding. None do today.

## Gap 3 — no prompt-side per-candidate cost

**Current behaviour:** the gate measures elapsed wall-clock for the *entire* `fn(candidates)` call. It does not know the cost of any individual candidate, nor does it use `len(candidates)` for any logic other than accounting (`candidates_in`, `candidates_out`, `shed_count`). The only proxy is the wall-clock for the batch.

**Why it's not a bug today:** the gate's contract is "post-hoc budget reporter with pre-shed advisory." It does not promise per-candidate accounting. The resolver's `fn` does its own per-candidate work inside `rank_candidates` and the bias step, but it does not surface that to the gate.

**What would have to change to address it:** change `fn`'s signature from `Callable[[list[T]], Any]` to something that yields per-candidate timing (e.g. `Callable[[T], tuple[Any, float]]` or a generator). The gate would aggregate timings and decide whether to stop early. This is a non-trivial API change.

**Operator decision needed:** yes — depends on whether any future workload has heterogeneous candidate costs.

## Gap 4 — `soft_ms > max_ms` is silently allowed

**Current behaviour:** `TimeoutConfig` has no `__post_init__` validation. A config with `soft_ms=200.0` and `max_ms=100.0` is accepted as-is. The gate then computes `budget_pct = elapsed_ms / cfg.max_ms * 100` (still works) and `fast_path = elapsed_ms <= cfg.soft_ms` (now trivially `True` for almost any elapsed time). `adapt_budget` also accepts the inverted config.

**Why it's not a bug today:** nothing in the codebase constructs such a config. The defaults (`max_ms=100`, `soft_ms=50`) are sane, and `load_timeout_config` reads JSON without bounds-checking. If the JSON file holds garbage, the gate logs a warning and falls back to defaults.

**What would have to change to address it:** add a `__post_init__` method on `TimeoutConfig` that raises `ValueError` if `soft_ms > max_ms` (or `>=`, depending on the semantic). This is a one-line change with no consumer impact (no current code path produces the bad case), and the existing tests would still pass.

**Operator decision needed:** low-risk, but the operator should confirm that "validation" is the contract they want. An alternative is to clamp (`soft_ms = min(soft_ms, max_ms)`), which silently fixes the case without surfacing it.

## Gap 5 — `adapt_budget` only tunes `soft_ms`

**Current behaviour:** `adapt_budget(history, config) -> TimeoutConfig` returns a *new* `TimeoutConfig` with `soft_ms` adjusted and all other fields copied unchanged. `max_ms`, `shed_strategy`, and `history_window` are never touched by the adaptive loop.

**Why it's not a bug today:** the heuristic (line 217–222) is intentionally narrow — it only tunes the *target*, leaving the *ceiling* and *strategy* as operator-set values. This is a design choice, not an oversight.

**What would have to change to address it:** expand the heuristic to also tune `max_ms` (with appropriate floors), `shed_strategy` (e.g. switch from "rank" to "random" when the candidate distribution is uniform), and `history_window` (e.g. shrink when the workload is steady-state, grow when it's bursty). Each of these adds a parameter and a test case.

**Operator decision needed:** yes — depends on whether the workspace's workload has ever been observed to need adaptive strategy switching. There is no evidence today that it does.

## Summary table

| # | Gap | Risk today | Operator action required |
|---|-----|------------|--------------------------|
| 1 | No enforcement | Low (callers construct short `fn`s) | Confirm need, then design |
| 2 | Pre-shed only | Low (resolver does not need reactive shed) | Confirm need, then design |
| 3 | No per-candidate cost | Low (no heterogeneous workloads today) | Confirm need, then design |
| 4 | `soft_ms > max_ms` allowed | Negligible (no current path produces it) | Optional one-line `__post_init__` clamp/raise |
| 5 | `adapt_budget` only tunes `soft_ms` | Low (narrow heuristic is intentional) | Confirm need, then expand |

## Consumer reference (for context)

`xobpm/resolver.py:320–380` consumes the gate:

```python
gate_result: GateResult = gate(
    _rank_and_bias,
    raw_candidates,
    config=self._timeout_config,
)
ranked_with_bias = gate_result.result or []
# ...
if not gate_result.fast_path_hit:
    reasons.append(
        f"Gate: {gate_result.elapsed_ms:.1f}ms exceeded soft_ms; "
        f"shed {gate_result.shed_count} candidate(s)."
    )
```

The resolver relies on `GateResult.result`, `.fast_path_hit`, `.elapsed_ms`, and
`.shed_count`. None of these are affected by any of the five gaps above —
today's gaps are about *future* capability, not current behaviour.
