# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **Measure before you cite.** This file has been confidently wrong about countable things
> more than once (`xobpm/CLAUDE.md` history: "five renderers" → six; "four-pedal automation"
> → six; "278 tests" → 493; "5 tron-health probes" → 6). Count it, don't quote it. If
> something here disagrees with `tests/` output or a code listing, the latter wins and this
> file is wrong.

## Read order

1. Workspace root `CLAUDE.md` (it carries the hook layer, the `UV_CACHE_DIR` /
   `unset VIRTUAL_ENV` rules, the `pyproject.toml` policy, and the boundary into other
   packages — all authoritative).
2. This file — architecture, invariants, harvest facts that are package-specific.
3. `AGENTS.md` in this directory — the short operational contract.
4. `README.md` — the model, the chain DSL, emit targets, exit codes, the cloud delivery loop.

## Quick start

Common CLI usage for development:

```bash
uv run xobpm scan                 # harvest every catalog into ./rack.json
uv run xobpm describe eq          # see a pedal's knobs
uv run xobpm run --chain 'eq:master=0~127@5/tron_health' # sweep and run
```

## Commands

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
uv sync --group dev
uv run python -m pytest -q                                 # 1034 passed, 2 skipped, 0 failed (2026-08-25); XOBPM_WORKSPACE not required
uv run python scripts/scope_synthesis.py                  # measurement gate; non-zero exit on envelope/emit failure
uv run ruff check .                                        # clean (2026-08-25); root debug harnesses are extend-exclude'd, pyproject.toml:61
```

Per-file / per-test:

```bash
uv run python -m pytest tests/test_safety.py -q
uv run python -m pytest tests/test_safety.py tests/test_automation.py -q   # the two invariant suites
uv run python -m pytest "tests/test_studio.py::test_run_chain_unknown_knob_is_422_not_500" -q
uv run python -m pytest -k "run_chain" -q
uv run ruff check xobpm/api.py
```

`uv run pytest` (bare) is unsafe in this tree — console-script shebangs were baked against
paths that no longer exist. `uv run python -m pytest` works everywhere; in *this* package
`uv run pytest` also happens to work because the shebang is correct, but prefer the
`-m` form to match the workspace's documented convention.

Do **not** run `xobpm run` against a mutating pedal without reading the mutation invariants
below — `run_frames` will refuse the whole frame if anything is ambiguous, and that is the
correct behaviour, not a bug.

## Architecture

Strict layering, bottom up — each module depends only on those below it:

| Module | Holds |
|---|---|
| `knob.py` | `Knob` — one typed, ranged parameter. |
| `sweep.py` | `LinearSweep`, `SetSweep`, `WaveSweep` — expansion. |
| `binding.py` | `EnvBinding`, `ArgvBinding`, `JsonBinding`, `PhraseBinding`, `PythonBinding`. |
| `chain.py` | The DSL parser. |
| `pedal.py` | `Pedal`, `Rack`. |
| `board.py` | `Board`, `Frame` — resolution and expansion. |
| `emit.py` | **Six** renderers (`plan`, `env`, `argv`, `json`, `phrase`, `easyeffects`) in `EMITTERS`. |
| `run.py` | The executor and the mutation gate. |
| `patch.py` | TOML rigs, JSON racks. |
| `paths.py` | Workspace location. |
| `automation.py` | The **six** DSP/telemetry pedals (`spatial`, `crossover`, `series_filter`, `reverb_shimmer`, `ping_pong_delay`, `thermal_washout`) plus the four preset board builders. |
| `harvest/` | Catalog adapters. |
| `cli.py` | The combined interface. |

Above the strict layering sit the **surfaces** — they are not layered and may import each
other; treat the core as the stable contract:

| Module | Holds |
|---|---|
| `api.py` | `XobpmApiServer`, `/api/*` routes, Studio static handler, `build_studio_rack()`. |
| `studio/` | Browser surface: `index.html`, `studio.css`, `studio.js`. Vanilla, no build step. Holds **no** pedal name, range, or default of its own — `tests/test_studio.py`'s anti-drift guard enforces this. |
| `placement.py` | The time axis (`make_placement_pedal()`, `AutomationCurve`/`CurveSweep`). |
| `session.py` | `LiveSession` — live gauges, health decay, routing/circuit state. |
| `governance.py` | SISA classification, HITL approval queue, rollback tokens. |
| `mcp_server.py` | Stdlib MCP server (no `mcp` PyPI — it needs `_ssl`, which this host's interpreter lacks). |
| `apparat_bridge.py` | Wiring rack + session + ledger for mangrove's Apparat phases. |
| `resolver.py` | Natural-language prompt → parameter modulation plan (`xobpm resolve`). |
| `dsp_adapter.py` | EasyEffects preset and PipeWire `pw-link` emission. Adaptive stack: a plugin whose source pedal is absent is emitted with `bypass: true`, not dropped — `plugins_order` stays stable across frames. Radiance is looked up under `thermal_radiance` and normalized against `RADIANCE_FULL_SCALE_LUX=1000` before contributing to reverb `amount`. |
| `callables.py` | `fx()` — custom Python callables as pedals. **Depends on `build_automation_rack()`'s exact shape.** |
| `workflow_adapter.py` / `workflow_engine.py` | `xobpm workflow` topology checks. `workflow_engine` is in-package stdlib-only — it replaced a relative-path shellout that reached outside the package. |
| `gemini_bridge.py` | Gemini live-API integration. |
| `runtime_intel.py` | Advisory reads served over MCP: `contextualize`, `grounded_insight`, `infer_runtime_signal`, `interpret_env_call`. All return `executable: False`. |
| `modulation.py` | Native modulation shapes, including the `cruise` tail-FX planner. |
| `security.py` | HMAC payload signatures for MCP requests. |
| `mcp_stdio.py` | JSON-RPC 2.0 stdio transport. Entry point for `.mcp.json`. |

The two rack builders are **not interchangeable**:

- `build_automation_rack()` (`automation.py`) returns **6** pedals — the *shared* one.
  `callables.fx()`, `harvest_automation()`, `tests/test_automation.py`, and
  `tests/test_preset_parity.py` all depend on that exact shape.
- `build_studio_rack()` (`api.py`) returns those **plus `placement`** — `XobpmApiServer`'s
  default, so the Studio can expose the time axis.

**Do not fold placement into the shared function** — it was considered and rejected because
every consumer above would ripple. Adding pedals to the Studio rack is safe precisely
because `Board.resolve()` only binds pedals a chain actually names.

- `boards/` holds TOML rigs — one per preset. `automation.toml` mirrors `automation.py`
  preset builders (asserted by `test_builder_and_toml_preset_definitions_agree`).
  `easymix.toml` is the custom intro/body preset that exercises `dsp_adapter` end-to-end.
  Other rigs: `apparat.toml`, `health.toml`.

## Extending xobpm

Adding new components requires updating several layers:

- **Binding kind**: dataclass in `binding.py` (`default_mutates`/`render`/`to_dict`) → `_BINDING_TYPES` + `binding_from_dict` → `emit.actions_for` → `run._run_action` → assert `default_mutates` in `test_safety.py`.
- **Sweep shape**: `sweep.py` (`values`/`to_dict`/`render`) → `sweep_from_dict` → `chain.parse_value` → round-trip case in `test_sweep.py`.
- **Harvest adapter**: module in `harvest/` returning `Rack`, registered in `ADAPTERS`. Must accept pre-read payload (fixture-driven tests), validate payload not exit code, set `mutates` from catalog.
- **Emit target**: function in `emit.py`, registered in `EMITTERS`. Raise `EmitError` naming board when no pedal matches, never emit empty doc.

## Invariants

These are asserted in `tests/test_safety.py`. If a change breaks one, **fix the code, not
the test.** The invariants:

1. **Fail closed on mutation.** `Pedal.effective_mutates` returns `True` whenever the
   answer is not *provably* no. Unknown bindings mutate. Only `EnvBinding` and
   `PhraseBinding` are inherently safe.
2. **Never partially execute a frame.** `run_frames` classifies the whole frame first.
   One mutating pedal defers the entire frame; a deferred frame must leave `actions == []`.
3. **Never `shell=True`, never a shell string.** `argv` is a list everywhere. The
   executable must satisfy `paths.is_inside_workspace`.
4. **Never apply a JSON patch.** `JsonBinding` emits; an operator applies.
5. **Strict ranges, explicit clamping.** `Knob.coerce` raises out of range; `Knob.clamp`
   is the opt-in knob-stop, reserved for sweep endpoints and harvested defaults.
6. **Refuse, don't truncate.** `Board.resolve` raises past `max_frames` with the real
   count and the contributing axes. There is no unbounded mode and no silent cap.
7. **Pedals are independent.** No frame passing. Each pedal contributes its own namespaced
   block; a board's meaning does not depend on evaluation order.

## Harvest adapters — measured facts

The adapters encode *measured* behaviour of galvastron, mangrove and tron-health, including
places where those packages' own docs are wrong. **`tests/fixtures/` holds real captured
output** — regenerate only when a catalog's wire shape genuinely changes, and say so in the
commit.

**galvastron** (`harvest/galvastron.py`):
- The binary **exits 0 even when policy loading fails**, printing the error to stdout.
  The exit code is deliberately not checked; `validate_payload` gates on
  `schema_version == "galvastron.control.v1"` instead.
- `findDefaultPath` probes `./`, `../`, `../../` — never `config/`. A byte-identical
  duplicate at the package root is the only reason the default works; `GALVASTRON_DATA_POLICY`
  is always set explicitly.
- Both CLIs exit 4 without `TRON_OPERATOR`, so every command pedal supplies one.
- `mutation` from `control-json` is the authority for the execute/emit split — the same
  flag `isMutatingCommand` consults.

**mangrove** (`harvest/mangrove.py`):
- Runs mangrove's own `.venv/bin/python` in a subprocess. In-process import is wrong:
  `pythonpath = ["mangrove_platform", "."]` makes `import mcp` resolve to the local package
  rather than the installed distribution.
- Imports the *package* `mangrove_platform.apparat`, not just the module, so `__init__.py`
  runs and registers its six phases.
- **13 phases**, not 17. The workspace `CLAUDE.md` says 17; that is stale.
- Six are registered with `signature=None`, bypassing parameter validation. Harvested as
  zero-knob pedals.
- `compliance_baseline` is in `KNOWN_MUTATING` because it writes LICENSE, NOTICE and
  TERMS_OF_ENGAGEMENT.md.

**tron-health** (`harvest/tronhealth.py`)
- Six probes, not the five the package docs claim. The sixth is `sites`.
- Bands are assigned by **registration index**: 0-2 low, 3 mid, 4 high, 5+ mid.
  Inserting a probe in the first five silently re-bands the others.
- `eq.go`'s header comment says HI defaults to 0; the code sets **96**. The code
  is the authority. `EQ_DEFAULTS` matches the code.

## The MCP surface — the facts a caller needs

Measured by driving all 12 tools end to end on 2026-08-25, not read from the
schemas. The schemas are advisory: **`handle_tool_call` performs no
`inputSchema` validation** — there is no validator in `mcp_server.py`. Every
guarantee below is enforced in Python or not at all.

**Trust is checked before danger, and gates read-only calls too.**
`DEFAULT_TRUSTED_SOURCES` is three entries (`operator://console`,
`node://edge-audio-ingress-01`, `apparat://sisa`) plus the
`TRUSTED_SOURCE_PREFIXES` family (`gemini://`). An unrecognised `source_id` is
routed to HITL **even when `mutating=False`** — `governance.py`'s
`elif not is_trusted:`, asserted by
`tests/test_error_handling_and_debug.py::test_untrusted_source_forces_hitl`.

This is deliberate, and it is the same fail-closed shape as the mutation
invariant one axis over. `source_id` is a self-asserted string with no
authentication anywhere in `classify()`, and a read returns live DSP state,
session health, trust, circuit state and the last 10 audit entries. *"Read-only"
bounds the write, not the disclosure.* **Widening the trust list — or moving that
branch behind `if mutating` — removes a safety property.** Use
`operator://console` rather than making a demo green.

Note also that `XOBPM_NOISE_THRESHOLD` and `XOBPM_MAX_DEPTH` are
env-overridable but the trust list deliberately is not. An env var that widens
trust is a privilege-escalation vector; do not add one for symmetry.

**Approving a HITL call does not resume the halted pipeline.** `approve_hitl`
pops the queue entry and appends a reason — nothing more. The caller must
re-issue `apparat_execute_pipeline` itself. This is the single most surprising
fact on this surface and appears nowhere in the code as even a comment.

**A gated pipeline stops after `initiate` with `output_frames == []`.** That is
the gate working, not a failure. Anything downstream that expects frames must
handle the empty case — `grounded_insight` raises on an empty `input_values`.

**Temporal comparability is stricter than it looks.** `contextualize` matches on
`kind` **and** `source` (and `circuit_state` when the current event carries
one), then needs **two or more** parallels before confidence rises above `0.0`.
A returned `0.0` means *no evidence*, not *weak evidence* — read
`comparable_count` and `basis_kind` (`insufficient` / `agreeing` / `mixed`) to
tell them apart. Do not infer the case from the confidence constants.
Every event in both `current` and `history` **requires `event_id`, `kind` and
`source`**; the rejection names the offending slot (`history[3]`).

**Rollback tokens are single-use.** A spent or unknown token returns
`{"status": "ERROR", ...}` — never `null`. A successful rollback also rewrites
shared `session.dsp`, so `active_chain_dsl` changes for every later call.

**Ledger state is in-process, per-server-lifetime, and there is no reset tool.**
`call_history`, `snapshots`, `pending_hitl_queue` and the three counters
accumulate for the life of the stdio child. Consequences: absolute metric
assertions are single-shot (a first-traffic `hitl_rate: 1.0` is meaningless
later), `pending_hitl_tasks` never decreases on its own, and **a single
`DENY_UNSAFE` permanently decays `session.health`/`trust` by `-0.25`/`-0.35`**.
Since `grounded_insight` confidence is `min(health, trust)`, one denial lowers
every later confidence on that server. Assert deltas, not absolutes; restart the
child when you need a clean ledger.

> A reset tool was considered and rejected. A state-clearing tool on a
> governance surface hands any caller a way to erase the audit trail and drain
> the pending HITL queue without a decision.

## Testing

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR=/tmp/claude-1000/uvcache   # uv cannot write ~/.cache/uv under the sandbox
export XOBPM_WORKSPACE=/home/cable/projects/binbags                 # REQUIRED here — see below
unset VIRTUAL_ENV && uv sync --group dev

unset VIRTUAL_ENV && uv run python -m pytest -q
unset VIRTUAL_ENV && uv run ruff check .
```

> **`XOBPM_WORKSPACE` is mandatory in this checkout, and omitting it looks like a
> broken test suite.** `paths.workspace_root()` walks upward for the markers
> `CLAUDE.md` **and** `code/project/repo`, and `paths.repo()` then joins
> `code/project/repo/<name>`. This tree is laid out as `code/base/repos/`, so the
> walk never matches and raises `WorkspaceError`. That single failure aborts
> collection of `tests/test_harvest.py` and takes the whole suite down with it —
> plus four unrelated-looking failures in `test_callables`, `test_safety` and
> `test_coverage_boost`. All five have one cause. Measured 2026-08-25: bare
> `pytest` reports `4 failed, 421 passed` with a collection error; with the
> variable set, **459 passed**.
>
> This is the documented "one test file can abort a whole suite's collection"
> gotcha, live again. Set the variable before concluding anything is broken.

`uv run python -m pytest` is the documented form because it ignores the console
script's baked-in shebang, which has drifted elsewhere in this tree. In *this*
package `uv run pytest` also works — the shebang is correct.

### Baseline — measured 2026-08-25

**This is the one baseline for the package.** `AGENTS.md` used to carry a second,
different number; it now points here. One number, one place.

| Check | Result |
| --- | --- |
| `pytest` full suite (with `XOBPM_WORKSPACE` set) | **459 passed, 5 skipped, 0 failed** |
| `ruff check .` | **clean — All checks passed** |

The previous entry claimed 278 and `AGENTS.md` claimed 183; both predated the
runtime/governance modules and neither was reachable without `XOBPM_WORKSPACE`.
Ruff had drifted to 7 errors (`W292` ×4, `I001` ×2, `B905`) — all in the newer
untracked modules — and is clean again as of this measurement.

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

- **Stdlib only at the API boundary.** `pyproject.toml` currently lists `numpy>=2.0` as a
  runtime dependency for the synthesis/spatial intelligence layer — added by operator
  decision 2026-08-24 (BSD-licensed; satisfies MIT-only rule). Treat this as a closed
  decision, not a precedent: any further runtime dependency is an operator call, not a fix.
- `uv run` for all Python. Never bare `pip` or `python`.
- Ruff config matches mangrove's: line-length 100, `select = [B,E,F,I,S,UP,W]`, `E501`
  ignored. Keep it clean — `ruff check .` is the contract.
- Bindings and knobs are frozen dataclasses with `slots=True`.
- Every user-triggerable error type is listed in `cli._USER_ERRORS` and becomes a clean
  message, never a traceback.
- `cli.py` exposes module-level `stdout`/`stderr` writer seams; tests swap them via
  `monkeypatch`. Preserve those seams.

## Scope decisions on record

Chosen deliberately; reopen only with the operator.

- **Sweeps yes; frame passing, macro knobs and threshold gating no.** Sweeps are the
  payload — one spec becoming a batch. The other three were considered and cut to keep
  resolution total and order-independent.
- **Execute for reads, emit for writes** rather than emit-only or execute-behind-a-flag.
- **New package, not an extension of an existing one.** Nothing outside
  `code/project/repo/xobpm/` is modified by this package. Subprocess calls into galvastron,
  mangrove, and tron-health are the only reach-out, and they reach read-only wire formats.
- **Rendering is idempotent, not identity-preserving.** `0.5~2.0@4` normalises to `0.5~2@4`.
  Repeated save/load must not keep rewriting a stored rig; exact text preservation is not
  promised.

## Host gotchas (this package)

- `uv` writes to `~/.cache/uv`, which is not writable under the tool sandbox. Set
  `UV_CACHE_DIR` to a writable path before any `uv` command in an agent session.
- This package's `.claude/` has **no** `settings.json` — only `settings.local.json` (MCP
  server toggles). The four workspace `PreToolUse` hooks are inert for a session rooted
  here; `money-tripwire.sh` not firing is the part that matters most. A proposed
  `settings.json` is staged at `docs/settings.json.staged` for the operator to install —
  the agent cannot write there itself (`workspace-boundary-check.sh` denies any path
  containing `.claude/`). See `docs/DEBUG_REPORT_2026-08-24.md` for the analysis.
- `pyproject.toml` `addopts = ["--strict-markers", …]` requires every custom marker to be
  registered. `asyncio` is. If you add a marker, register it in the same place.
- `paths.workspace_root()` first walks up for both `_MARKERS` (`CLAUDE.md` + `code/project/repo`,
  `paths.py:19,36-39`), then falls back to the first parent holding `pyproject.toml` or
  `CLAUDE.md` (`paths.py:41-44`, added 2026-08-25). In a standalone checkout that resolves to
  the package root, so `XOBPM_WORKSPACE` is **no longer required** — `tests/test_harvest.py`
  collects and passes without it, and the old `--ignore=tests/test_harvest.py` workaround is
  dead (it silently drops 36 tests). Note the fallback silences the error without restoring
  the semantics: `paths.repo("galvastron")` now points *inside* the checkout, so harvesting
  against a real sibling package still needs the sibling at `code/project/repo/<name>` under
  a root holding the markers — there is **no env override** to redirect this.
  `XOBPM_WORKSPACE` is no longer read by `workspace_root()`; it was removed in
  2026-08-25 to close Bypass B in `docs/consent-hierarchy-audit-2026-08-25.md`
  (a hostile override such as `XOBPM_WORKSPACE=/` previously made
  `is_inside_workspace()` return `True` for every path on the host).
