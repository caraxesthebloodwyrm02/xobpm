# AGENTS.md — xobpm

## Read order
1. `xobpm/CLAUDE.md` — architecture, invariants, harvest facts (package authority)
2. This file — operational contract
3. The module you are about to edit — read before write

## Hard rules
- `uv run` for all Python; never bare `pip`/`python`.
- `uv run python -m pytest` — never `uv run pytest` (shebang drift).
- `unset VIRTUAL_ENV` before any `uv` command; set `UV_CACHE_DIR` to writable path (`${TMPDIR:-/tmp}/uv-cache` — `~/.cache/uv` denied in sandbox).
- Runtime deps: `numpy`, `fastapi`, `pandas`, `matplotlib` (see `pyproject.toml`). Adding another needs operator decision. No GPL/AGPL.
- Conventional commits with scope: `feat(xobpm): ...`. Stage explicit paths, never `git add -A`.
- Never write outside `xobpm/` without saying so (must not modify `galvastron`/`mangrove`/`playground`).

## Invariants (asserted in `tests/test_safety.py` — fix code, not test)
1. Mutation fails closed — unknown means mutating.
2. Frame with any mutating pedal executes nothing (`actions == []`).
3. `argv` is list; `shell=True` never appears.
4. Executables must satisfy `paths.is_inside_workspace`.
5. JSON patches emitted, never applied (`JsonBinding` → `status="skipped"`).
6. Expansion past `max_frames` refuses with real count + axes; never truncates.

## Layout
- `xobpm/knob.py` `sweep.py` `binding.py` `chain.py` `pedal.py` `board.py` `emit.py` `run.py` — strict bottom-up; each depends only on layers below.
- `xobpm/automation.py` — 6 DSP pedals (`spatial`, `crossover`, `series_filter`, `reverb_shimmer`, `ping_pong_delay`, `thermal_washout`) + 4 preset board builders; pinned by `tests/test_automation.py`.
- `xobpm/api.py:build_studio_rack()` — those 6 **plus `placement`** (time axis). Don't fold `placement` into `build_automation_rack()` — breaks `callables.fx()` and harvest consumers.
- `xobpm/studio/` — vanilla HTML/CSS/JS, no build step; holds no ranges/names (enforced by `tests/test_studio.py` anti-drift guard).
- `xobpm/harvest/` — catalog adapters; `xobpm/api.py` `mcp_server.py` `apparat_bridge.py` `workflow_engine.py` etc. are surfaces atop core, not part of layering.
- `boards/automation.toml` mirrors `automation.py` presets — change one, change both (`test_builder_and_toml_preset_definitions_agree`).

## Commands
```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
export XOBPM_WORKSPACE=/home/cable/projects/binbags   # or the suite aborts collection
uv sync --group dev
uv run python -m pytest -q                            # full suite; aborts on test_harvest without XOBPM_WORKSPACE
uv run python -m pytest -q --ignore=tests/test_harvest.py  # skips collection abort; 6 workspace-path tests still fail without XOBPM_WORKSPACE
uv run ruff check .                                   # package code clean; ~4 errors in untracked root harnesses
uv run python -m pytest tests/test_safety.py -q       # one file
uv run python -m pytest "tests/test_studio.py::test_run_chain_unknown_knob_is_422_not_500" -q  # one test
uv run python -m pytest -k "run_chain" -q             # by substring
```

After touching `pedal.py`/`run.py`/`binding.py`/either rack builder:
```bash
unset VIRTUAL_ENV && uv run python -m pytest tests/test_safety.py tests/test_automation.py -q
```

**Baseline lives in `CLAUDE.md` §"Baseline" — one number, one place.** Do not
copy it here; this file carried a second, stale count for months. This package
has no accepted failures.

Without `XOBPM_WORKSPACE` the suite looks broken and is not — `paths.py` expects
a `code/project/repo/` layout this checkout does not have. `CLAUDE.md` §Testing
has the detail.

CI (`ci.yml` on `main` + `codex/cloud`): `uv sync --locked --group dev` → `pytest -q` → `ruff check .` → `uv build`. Release (`release.yml`) on `v*` tags verifies tag==`pyproject.toml` version.

Fixtures in `tests/fixtures/` are real captured catalog output — regenerate only when wire shape changes; note in commit message.

## Running the MCP server

`.mcp.json` launches `uv run --no-sync python -m xobpm.mcp_stdio` as a stdio
child. It exposes 12 tools behind a governance gate whose behaviour is not
obvious from the schemas — read `CLAUDE.md` §"The MCP surface — the facts a
caller needs" before calling them. The two that catch people: an **untrusted
`source_id` is gated even on a read-only call**, and **approving a HITL call
does not resume the halted pipeline**.

`docs/workflows/xobpm-runtime-pass.js` drives one full pass through the surface
and is the executable reference.

## Adding things
- **Binding kind**: dataclass in `binding.py` (`default_mutates`/`render`/`to_dict`) → `_BINDING_TYPES` + `binding_from_dict` → `emit.actions_for` → `run._run_action` → assert `default_mutates` in `test_safety.py`.
- **Sweep shape**: `sweep.py` (`values`/`to_dict`/`render`) → `sweep_from_dict` → `chain.parse_value` → round-trip case in `test_sweep.py`.
- **Harvest adapter**: module in `harvest/` returning `Rack`, registered in `ADAPTERS`. Must accept pre-read payload (fixture-driven), validate payload not exit code, set `mutates` from catalog.
- **Emit target**: function in `emit.py`, registered in `EMITTERS`. Raise `EmitError` naming board when no pedal matches, never emit empty doc.

## Before claiming anything about another package
Measure it — run binary, dump registry, read source (`xobpm/CLAUDE.md` documents drift: workspace claimed 17 mangrove phases → 13; tron-health 5 probes → 6). Record file:line.

## Security ruleset
Human-readable: `.agents/rules/security_permissions.md`; machine-readable: `.agents/config.json` — must agree. Verified by `tests/test_security_ruleset.py` (9 tests: workspace check, no `shell=True`, `JsonBinding` skipped, loopback-only, denied `reset_apparat_processor`). If you add binding kind, runner path, or MCP server, extend that test.
