# CLAUDE.md — xobpm

Package authority for `code/project/repo/xobpm/`. The workspace root
`CLAUDE.md` still wins for workspace-level facts; this file wins for xobpm.

## What this is

A control surface that gathers scattered codebase parameters into typed knobs on
named pedals, chains them into boards, expands sweeps into batches, and emits
into the configuration idioms the workspace already has.

**It is not a fifth configuration idiom.** The workspace already carries four
(env-bool, layered config, JSON-policy-plus-gate, skip-list-plus-threshold).
xobpm compiles *into* them. If you find yourself adding a runtime gate here,
stop — that belongs in the package that owns the behaviour.

## Architecture

Layers, bottom up. Each depends only on those below it.

| Module | Holds |
| --- | --- |
| `knob.py` | `Knob` — one typed, ranged parameter. No dependencies. |
| `sweep.py` | `LinearSweep`, `SetSweep`, `WaveSweep` — expansion. No dependencies. |
| `binding.py` | `EnvBinding`, `ArgvBinding`, `JsonBinding`, `PhraseBinding`, `PythonBinding` — what a pedal drives. |
| `chain.py` | The DSL parser. Depends on `sweep`. |
| `pedal.py` | `Pedal`, `Rack`. Depends on `knob`, `binding`, `chain`. |
| `board.py` | `Board`, `Frame` — resolution and expansion. Depends on `pedal`, `chain`, `sweep`. |
| `emit.py` | The five renderers. Depends on `board`, `pedal`, `binding`. |
| `run.py` | The executor and the mutation gate. Depends on `emit`, `paths`. |
| `patch.py` | TOML rigs, JSON racks. |
| `paths.py` | Workspace location. |
| `automation.py` | Native DSP and telemetry automation pedals (`spatial`, `crossover`, `series_filter`, `thermal_washout`). |
| `harvest/` | Catalog adapters (including `automation`). Depends on everything above. |
| `cli.py` | The combined interface. Top of the stack. |

## Invariants — do not break these

**Fail closed on mutation.** `Pedal.effective_mutates` returns `True` whenever
the answer is not provably no. A pedal with no explicit verdict and no binding
mutates. Unknown bindings mutate. `ArgvBinding`, `JsonBinding` and
`PythonBinding` default to mutating; only `EnvBinding` and `PhraseBinding` are
inherently safe, because setting a variable and rendering a string are not
actions.

**Never partially execute a frame.** `run_frames` classifies the whole frame
first. One mutating pedal defers all of it. A deferred frame must leave
`actions == []` — this is asserted in `tests/test_safety.py`.

**Never `shell=True`, never a shell string.** `argv` is a list everywhere. The
executable must satisfy `paths.is_inside_workspace`.

**Never apply a JSON patch.** `JsonBinding` emits; an operator applies.

**Strict ranges, explicit clamping.** `Knob.coerce` raises out of range so a
typo of `1270` for `127` surfaces. `Knob.clamp` is the opt-in knob-stop and is
only for sweep endpoints and harvested defaults, never operator input.

**Refuse, don't truncate.** `Board.resolve` raises past `max_frames` with the
real count and the contributing axes. There is no unbounded mode and no silent
cap.

**Pedals are independent.** No frame passing. Each pedal contributes its own
namespaced block; a board's meaning does not depend on evaluation order. This
was a deliberate scope decision, not an omission — do not add frame passing
without asking.

**Rendering is idempotent, not identity-preserving.** `0.5~2.0@4` normalises to
`0.5~2@4`. Repeated save/load must not keep rewriting a stored rig; exact text
preservation is not promised.

## Harvest adapters — the facts they encode

These were measured, not read from docs. Docs in this tree have drifted before.

**galvastron** (`harvest/galvastron.py`)
- The binary **exits 0 even when policy loading fails**, printing the error to
  stdout. The exit code is deliberately not checked; `validate_payload` gates on
  `schema_version == "galvastron.control.v1"` instead.
- `validate_payload` runs on *both* the live path and a caller-supplied payload.
  A test-injected fixture is held to the same standard.
- Both CLIs exit 4 without `TRON_OPERATOR`, so every command pedal supplies one.
- `findDefaultPath` probes `./`, `../`, `../../` — never `config/`. A
  byte-identical duplicate at the package root is the only reason the default
  works at all, so `GALVASTRON_DATA_POLICY` is always set explicitly.
- `mutation` from `control-json` is the authority for the execute/emit split.
  It is the same flag `isMutatingCommand` consults.

**mangrove** (`harvest/mangrove.py`)
- Runs mangrove's own `.venv/bin/python` in a subprocess. In-process import is
  wrong: `pythonpath = ["mangrove_platform", "."]` makes `import mcp` resolve to
  the local package rather than the installed distribution.
- Imports the *package* `mangrove_platform.apparat`, not just the module, so
  `__init__.py` runs and registers its six phases.
- **13 phases**, not 17. The workspace `CLAUDE.md` says 17; that is stale.
  `Phase` has 13 members and production registers 13.
- Six are registered with `signature=None`, bypassing parameter validation.
  Harvested as zero-knob pedals. `mcp/apparat_logic.py` re-registers those same
  six with `signature={}`; whichever import lands last wins.
- `compliance_baseline` is in `KNOWN_MUTATING` because it writes LICENSE,
  NOTICE and TERMS_OF_ENGAGEMENT.md.
- Phase handlers take `(processor, params)` and need a live processor, so they
  are bound to a `PhraseBinding` that renders mangrove's own step syntax rather
  than a `PythonBinding` that could never be called.

**tron-health** (`harvest/tronhealth.py`)
- Six probes, not the five the package docs claim. The sixth is `sites`.
- Bands are assigned by **registration index**: 0-2 low, 3 mid, 4 high, 5+ mid.
  Inserting a probe in the first five silently re-bands the others.
- `eq.go`'s header comment says HI defaults to 0; the code sets **96**. The code
  is the authority. `EQ_DEFAULTS` matches the code.

## Testing

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR=/tmp/claude-1000/uvcache   # uv cannot write ~/.cache/uv under the sandbox
unset VIRTUAL_ENV && uv sync --group dev

# Full test suite — collects whole, no --ignore needed
unset VIRTUAL_ENV && uv run python -m pytest -q

unset VIRTUAL_ENV && uv run ruff check .
```

**Standalone checkout (this repo alone, and CI):** there is no workspace above
it, so `paths.workspace_root()` raises and 24 tests fail. Set
`XOBPM_WORKSPACE="$PWD"` — the documented override — and the suite is green:
**432 passed, 5 skipped** (measured 2026-11-16). The five skips are the
workspace-only integration tests: the two live catalog harvests and the three
`TestWorkflowCommand` tests, which need `scripts/tree_shaped_workflow.py` from
the outer workspace. `-rs` prints each skip's reason.

`.github/workflows/ci.yml` runs exactly this — `uv sync --locked`, ruff, pytest —
on every push and PR, and uploads both logs as the `ci-logs` artifact. `--locked`
means a stale `uv.lock` fails the run rather than being silently re-resolved.

**Known divergence, not yet fixed:** `workflow_adapter.py` locates the workspace
with a hard-coded `../../../../..` rather than `paths.workspace_root()`, so it
ignores `XOBPM_WORKSPACE`. Identical inside the workspace; outside it, it resolves
to an arbitrary ancestor. `default_workflow_script()` is the single definition of
that path — tests skip on it rather than duplicating the arithmetic.

`uv run python -m pytest` is the documented form because it ignores the console
script's baked-in shebang, which has drifted elsewhere in this tree. In *this*
package `uv run pytest` also works — the shebang is correct.

### Baseline — measured 2026-08-17

| Check | Result |
| --- | --- |
| `pytest` full suite | **278 passed, 0 failed, 0 errors** |
| `ruff check .` | **clean — All checks passed** |

Both re-run after every change below. The suite collects whole — the three
`--ignore=` flags older revisions required are obsolete, since the `asyncio`
marker is now registered in `[tool.pytest.ini_options]` (which resolved it
without taking on `pytest-asyncio`, so `dependencies = []` still holds).

#### What the 2026-08-16 revision of this file got wrong

It stated the suite was green (**"All passed, 0 failed, 0 errors"**) and then
listed **6 failures** immediately below. Both were stale, and the failure list
was wrong in substance: measured on 2026-08-17 the real set was five different
tests, and only `test_toml_preset_boards_dsl_conformity` overlapped. The
`test_cli_governance`, `test_emit` and `test_gemini_integration` failures were
already fixed; the `'Rack' object has no attribute 'bind_chain'` narrative no
longer applied at all.

**Four of the five real failures lived in `tests/test_error_handling_and_debug.py`
— one of the three files that used to abort collection.** They had never run.
Expect this whenever a collection-abort is repaired: the failure count goes *up*
first, and that is the instrument working, not a regression.

#### The five causes, and how they were resolved

1. **Two preset boards exceeded `DEFAULT_MAX_FRAMES`** — `spatial-expansion` at
   512, `massano-transition` at 4096. The guard was correct; the presets were
   not. Narrowed (see below).
2. **`test_sweep_step_limit_exceeded`** asserted the phrase `"exceeds limit"`,
   which `BoardError` no longer uses. It now asserts the frame count and the
   contributing axes, i.e. what the refuse-don't-truncate invariant actually
   promises.
3. **Two waveform tests assumed a linear ramp reaching `hi`.** `WaveSweep`
   samples *one period, exclusive of the repeat* — its docstring and inline
   comment both say so. The tests were corrected, not the code.
4. **`test_unknown_pedal_resolution`** expected `BoardError`; resolution is a
   `Rack` concern and raises `PedalError`. The adjacent
   `test_unknown_knob_resolution` already used `PedalError` for the same layer.
   They are sibling `ValueError`s, not parent/child.
5. **`test_standard_interface_dsl_parsing_and_binding`** compared bound values
   to floats. `parse_chain` deliberately returns scalars as strings — *"the knob
   they land on decides their type"* — and binding does not coerce; `Knob.coerce`
   does. The test now goes through the knob.

Note the shape of 2–5: **four of five were tests contradicting their own
module's documented semantics.** When a test here disagrees with a docstring,
read the docstring first.

#### Preset boards are defined twice and must agree

Each preset exists in `xobpm/automation.py` *and* `boards/automation.toml`.
They had silently diverged in two ways: the TOML used linear sweeps (`~`) where
the builders used exponential (`^`), so same-named boards produced different
value sets; and both builders applied one uniform `steps` to every axis, so
calling them with defaults resolved past the cap and raised — while the TOML
entries loaded fine.

Resolved 2026-08-17: exponential is authoritative (a 25→5000 radius and a reverb
decay are perceptually logarithmic), and the builders take per-axis step counts
defaulting to the TOML's values. `steps` still works as a uniform override, so
existing callers are unaffected.

`test_builder_and_toml_preset_definitions_agree` now asserts the two sources
render identical chains and resolve to identical frame counts. **Change one
definition, change both** — that test is the only thing standing between these
and a third divergence.

| Board | Frames | Axes |
| --- | --- | --- |
| `sunrise-washout` | 64 | 8 × 8 |
| `spatial-expansion` | 256 | 8 × 8 × 4 |
| `massano-transition` | 256 | 2 × 8 × 2 × 8 |
| `strobe-isolation` | 25 | 5 × 5 |

`massano-transition` protects `decay` and `feedback` at full resolution — the
two params the transition is actually about — and collapses both `wet_dry` axes
to endpoints.

#### Lint: 431 → 0

- **~140 errors, including every `S101` in the tree, came from the three ad-hoc
  harness scripts at the package root** (`verify_interface_parameters.py` alone
  held 120, and 74 of the S101s). They are debugging aids, not package code, and
  are now listed in `[tool.ruff] extend-exclude`. They stay runnable. The
  Conventions claim that `S101` is enforced outside `tests/` is therefore now
  genuinely true — **zero S101 hits in package code**, which was always the case;
  the harnesses were masking it.
- 264 more were mechanical (`W293`, `I001`, `UP006`, `UP045`) and were taken by
  a plain `ruff check --fix`.

> **Protect `__init__.py` before running `--fix` here.** 19 public exports were
> flagged `F401 imported but unused` — they were simply missing from `__all__`,
> and an unguarded autofix would have **deleted** them, including
> `PatternClassifier`, which `tests/test_error_handling_and_debug.py` imports.
> In a package `__init__.py`, `F401` almost always means *absent from `__all__`*,
> not *dead import*; ruff says exactly that in the message. They are now listed.

The last 11 needed individual judgement rather than a flag, and were cleared
2026-08-17. **Ruff is now clean; keep it that way** — a green baseline is worth
more than the errors it replaced, because the next one to appear is signal.

| Rule | Count | How it was resolved |
| --- | --- | --- |
| `F841` | 6 | Bindings dropped, **calls kept** — every one had side effects the test or method depended on. `rerouted` and `prev_health`/`prev_trust` looked like half-finished report fields; `action` already encodes reroute state, so they went rather than growing the event dict. |
| `UP042` | 3 | `(str, Enum)` → `StrEnum`. Safe here **only because every member's value equals its name** and nothing stringifies them directly — all consumers use `.value`. Verify both before repeating this elsewhere: `StrEnum` makes `str(X.Y)` return `"Y"` where `(str, Enum)` returns `"X.Y"`. |
| `S110` | 1 | `api.py` now logs the close failure at debug instead of `pass`, matching the handler above it. Cleanup should not propagate, but it should be visible. |
| `S310` | 1 | **False positive, suppressed with justification.** The scheme is a literal `http://` and the host is pinned to `127.0.0.1`, so only the path is variable and cannot reach the scheme. `# noqa: S310` inline — not a config-level ignore, because the rule is right to fire on `urlopen` generally. |

`tests/fixtures/` holds real captured output from both live catalogs, so harvest
tests run without anything built. Two live tests at the bottom of
`test_harvest.py` skip when the artifacts are absent. Regenerate fixtures only
when a catalog's wire shape genuinely changes, and say so in the commit.

`cli.py` exposes module-level `stdout`/`stderr` writer seams; tests swap them
via `monkeypatch` rather than capturing the process. Preserve those seams.

## Conventions

- **Stdlib only.** `dependencies = []` is deliberate. Adding a runtime
  dependency needs an operator decision.
- `uv run` for all Python. Never bare `pip` or `python`.
- Ruff config matches mangrove's: line-length 100, `select = [B,E,F,I,S,UP,W]`,
  `E501` ignored.
- Bindings and knobs are frozen dataclasses with `slots=True`.
- Every error type a user can trigger is listed in `cli._USER_ERRORS` and
  becomes a clean message, never a traceback.

## Host gotchas

`uv` writes to `~/.cache/uv`, which is not writable under the tool sandbox. Set
`UV_CACHE_DIR` to a writable path before any `uv` command in an agent session.

## Scope decisions on record

Chosen deliberately; reopen only with the operator.

- **Sweeps yes; frame passing, macro knobs and threshold gating no.** Sweeps are
  the payload — one spec becoming a batch. The other three were considered and
  cut to keep resolution total and order-independent.
- **Execute for reads, emit for writes** rather than emit-only or
  execute-behind-a-flag.
- **New package, not an extension of an existing one.** Nothing outside
  `code/project/repo/xobpm/` is modified by this package.
