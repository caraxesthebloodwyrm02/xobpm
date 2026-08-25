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

**tron-health** (`harvest/tronhealth.py`):
- **Six** probes, not five. The sixth is `sites`.
- Bands are assigned by **registration index**: 0-2 low, 3 mid, 4 high, 5+ mid. Inserting
  a probe in the first five silently re-bands the others.
- `eq.go`'s header comment says HI defaults to 0; the code sets **96**. The code is the
  authority.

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
