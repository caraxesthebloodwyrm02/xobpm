# Debugging phase — progress tracker

Started 2026-08-24, against the plan at
`~/.claude/plans/create-an-interactive-interface-indexed-frost.md`. Baseline at
start: `476 passed, 0 failed`, ruff clean, branch `codex/cloud`.

Update this file as each item lands — status, the command that verified it, and
the measured result. Do not mark an item done on intent; only on a passing run.

| # | Gap | Status | Verified by | Result |
| --- | --- | --- | --- | --- |
| 1 | `/api/chain/run` — widen `except`, honour `max_frames`, add tests | **done** | `uv run python -m pytest tests/test_studio.py -k run_chain -q` | 6 new tests, all pass; confirmed 500→422 for the 3 error shapes named in the plan |
| 2 | `placement` pedal via `build_studio_rack()` | **done** | `uv run python -m pytest tests/test_studio.py -k placement -q` + `tests/test_automation.py` still 6-pedal | 4 new tests pass; `build_automation_rack()` still returns exactly 6 pedals, no placement (asserted directly) |
| 3 | Read-only-rack notice near Run button | **done** | visual review of `index.html`/`studio.css` diff | one-line note added, wrapped onto its own row, muted styling matching `.status-line` |
| 4 | Wheel packaging includes `xobpm/studio/*` | **done** | `uv build --wheel --out-dir <scratch>` + `unzip -l` | confirmed present: `index.html`, `studio.css`, `studio.js` — no `force-include` needed, default hatchling sweep works |
| 5 | Fixture refresh re-taken from a fresh galvastron build | **done** | `cd ../galvastron && make build`, re-run `scripts/refresh_fixtures.py`, diff | rebuilt binary (was 2026-08-20, now fresh); re-ran refresh script; diff against the pre-existing uncommitted change is byte-identical — the `TRON_DISPATCH_DEPTH` removal was correct, not a stale-binary artifact. `tests/test_harvest.py` (36 tests, incl. the 2 fixture-integrity tests) still green. |
| 6 | Doc drift: `xobpm/CLAUDE.md` baseline + local-only claim; `DEBUG_REPORT` §2/§3 rewrite; staged hook settings | **done** | file review | `CLAUDE.md` baseline table re-measured (278→486) with history kept, not erased; hook-gap section added under Host gotchas; `docs/settings.json.staged` written (omits `clyde-thermo-guard.sh` deliberately — see CLAUDE.md note); `DEBUG_REPORT_2026-08-24.md` §2/§3 corrected in place (original claims kept, marked CORRECTED, not silently edited away), §4 marked closed, new §5 added, summary table rewritten |
| 7 | `all_files.txt` — confirm with operator before deleting | **resolved 2026-08-24** | moved to `/home/cable/series/data/logs/xobpm/2026-08-24-0648-all_files-txt-transcript.txt` as a transcript-classified artifact per workspace convention | working-tree path removed; no longer pollutes `git status` |

## Follow-on: `/simplify` pass and the coercion 500s (same day)

Two further passes after the seven plan items closed.

**`/simplify` (4 parallel review agents — reuse, simplification, efficiency, altitude).**
Three findings applied: `expand_chain()` extracted into `xobpm/chain.py`, closing a
real duplication between `handle_expand_chain` and `tests/test_preset_parity.py`'s
`_studio_equivalent_chain` (the test's own docstring had flagged it as a KNOWN GAP
without closing it); the placement-default lookup in `handle_emit_chain` collapsed
(its four `.default is not None` guards were dead — `make_placement_pedal()`'s knobs
all carry hardcoded non-`None` defaults); and ~15 duplicated selectors removed from
`studio.css`, where an older and a newer timeline design both shipped and the
cascade silently picked the newer. Skipped with reasons: folding `placement` into
`EMITTERS` (real signature mismatch — `EMITTERS` returns `str`, placement returns
structured objects), generalising `_serve_static` (single call site), caching
`load_rig` (marginal at this scale).

**The coercion 500s — gap 1's missed half.** A background `/code-review` flagged four
suspects; **three were real and one was a false positive** (`Pedal.knob()` raises
`PedalError`, already in the caught tuple — verified, not assumed). The three real
ones: `handle_emit_chain` and `handle_run_chain` coerced `max_frames`/`timeout` with
a bare `int()` **above** their `try` block, so `{"max_frames": "abc"}` or a JSON
`null` raised `ValueError`/`TypeError` past the except tuple into the dispatcher's
blanket handler — HTTP 500 plus a traceback.

This is the same defect class gap 1 set out to fix, and widening the except tuple
never touched it, because the coercion happened before the `try`. **The guard was
placed one line too high.** Fixed with a shared `_int_param()` helper raising
`_BadRequest` → clean 400. Verified by negative control: the three run-chain cases
fail against the old code and pass against the fix. String-encoded ints (`"4096"`)
still accepted — the bare `int()` took them and the fix must not start refusing
input that already worked.

## Running baseline

| When | pytest | ruff |
| --- | --- | --- |
| start | 476 passed | clean |
| end of phase | 486 passed | clean |
| after `/simplify` | 486 passed | clean |
| after coercion fix | **493 passed** | **clean** |

`tests/test_safety.py` + `tests/test_automation.py` (the two invariant suites)
re-run in isolation: 26 passed — the shared `build_automation_rack()` 6-pedal
shape is confirmed untouched by `build_studio_rack()`.

## Live end-to-end check (curl, `xobpm serve --port 8099`, scratch instance)

- `GET /api/rack` and `POST /api/chain/expand` both list `placement` alongside
  the original 6 pedals.
- Placement knobs are live, not decorative: default chain → `lead_s=0.0`,
  `displaced=False`; `placement:division=8D,bpm=140,tail_s=0.5,lead_bias=0.2` →
  `lead_s=0.00625`, `displaced=True`.
- `/api/chain/run` happy path → `200`, `status: "executed"`.
- `/api/chain/run` with `series_filter:lpf_cutoff=99999` (the exact regression
  case from the plan) → **`422`** with `"knob 'lpf_cutoff': 99999.0 above
  maximum 20000.0"` — confirmed no longer a 500.
- Server process confirmed stopped after the check (`pgrep -af "xobpm serve"`
  returns nothing).

## All 7 plan items: done

Fixture/doc/backlog items (5, 6, 7) closed as documented above. Nothing
remaining in this phase's scope. Git commits not yet proposed — per operator
instruction ("fix bugs first, propose commits at the end"), that's the next
step, in chat, not a file update.
