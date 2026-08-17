# AGENTS.md — xobpm

Binding conventions for any agent editing this package. Read `CLAUDE.md` in this
directory first; it carries the architecture and the invariants. This file is
the short operational contract.

## Read order

1. Workspace root `/home/cable/series/CLAUDE.md`
2. This directory's `CLAUDE.md`
3. This file
4. The module you are about to edit — read before write, always

## Hard rules

- **`uv run` for all Python.** Never bare `pip` or `python`.
- **`uv run python -m pytest`**, never `uv run pytest`. Console-script shebangs
  in this tree have been baked against paths that no longer exist.
- **`unset VIRTUAL_ENV`** before any `uv` command.
- **Set `UV_CACHE_DIR`** to a writable path in an agent session; `~/.cache/uv`
  is denied by the tool sandbox.
- **Stdlib only.** `dependencies = []` in `pyproject.toml` is a decision, not an
  oversight.
- **MIT only.** No GPL/AGPL dependencies would be acceptable even if
  dependencies were.
- **Conventional commits with scope**, e.g. `feat(xobpm): add tri wave sweep`.
  Stage explicit paths. Never `git add -A`.
- **Never write outside this package** without saying so explicitly. xobpm
  modifies nothing in galvastron, mangrove or playground, and that property is
  the reason it was safe to add.

## The invariants you must not quietly break

Each of these is asserted in `tests/test_safety.py`. If you change one, the test
will tell you — do not "fix" the test to match.

1. Mutation fails closed. Unknown means mutating.
2. A frame with any mutating pedal executes nothing at all.
3. `argv` is a list; `shell=True` never appears.
4. Executables must resolve inside the workspace.
5. JSON patches are emitted, never applied.
6. Expansion past `max_frames` refuses with the real count; it never truncates.

## Before you claim something about another package

This tree has a documented history of docs asserting artifacts that do not
exist. The workspace `CLAUDE.md` currently says mangrove has 17 phases; it has
13. It describes a `verb_gate`/`transport_gate` split; neither string exists in
that repo. It cites `mangrove/CLAUDE.md` and `mangrove/AGENTS.md`; both were
deleted. It says tron-health has 5 probes; it has 6.

So: **measure it.** Run the binary, dump the registry, read the source. Then
record what you measured, with the file and line, and note when the docs
disagree. Every fact in this package's `CLAUDE.md` was verified that way.

## Testing

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
uv sync --group dev
uv run python -m pytest -q
uv run ruff check .
```

Baseline: **183 passed, ruff clean.** This package has no accepted failures.

Ship a test with every change. One test module per concern, mirroring the
existing split: `test_knob`, `test_chain`, `test_sweep`, `test_board`,
`test_emit`, `test_safety`, `test_harvest`, `test_cli`.

Fixtures in `tests/fixtures/` are real captured catalog output. Regenerate only
when a catalog's wire shape actually changes, and say so in the commit message —
a silently refreshed fixture hides a breaking change upstream.

## Adding things

**A binding kind** — add the dataclass to `binding.py` with `default_mutates`,
`render`, `to_dict`; register it in `_BINDING_TYPES` and `binding_from_dict`;
add a case to `emit.actions_for`; add a case to `run._run_action`; assert its
`default_mutates` in `test_safety.py`.

**A sweep shape** — add it to `sweep.py` with `values`, `to_dict`, `render`;
register in `sweep_from_dict`; teach `chain.parse_value` to recognise it; add a
`render` round-trip case to `test_sweep.py`.

**A harvest adapter** — a module in `harvest/` returning a `Rack`, registered in
`ADAPTERS`. It must accept a pre-read payload so tests can drive it from a
fixture, validate whatever it reads rather than trusting an exit code, and set
`mutates` from the catalog rather than guessing.

**An emit target** — a function in `emit.py`, registered in `EMITTERS`. Raise
`EmitError` naming the board when no pedal matches the target, rather than
emitting an empty document.
