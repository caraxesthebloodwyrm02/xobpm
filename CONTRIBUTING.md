# Contributing

**Audience: operator-internal.** This package is local-only and its publication
status is unresolved (`docs/TASKS.md` T-4). These rules bind the operator and any
agent working in this repository.

---

## The lane model

A lane is a fact about **authorisation**, not about difficulty. Lane B work is
often harder than lane C work; what separates them is who may approve it.

| Lane | Meaning | Authorised |
|---|---|---|
| **A** | Read-only: inspect, measure, run tests and lint | **yes**, standing |
| **B** | Local edit: change files in this package, add tests, update docs | **yes**, established by practice |
| **C** | Git write: `add`, commit, push, branch, merge | **NO** — held by explicit instruction |
| **D** | Outside the package: `.claude/`, workspace root, sibling packages | **NO** — hook-denied and/or operator-only |

Two standing prohibitions that no reading softens:

- **Never `git add -A` or `git add .`.** Explicit paths only. A broad stage is
  how an unrelated file, or a secret, gets committed by accident.
- **Nothing under any `.claude/` path.** The boundary hook denies it. A denial
  is a result to surface, never to route around — not with a renamed path, a
  different tool, a heredoc, a symlink, or a subagent.

## Before you change anything

1. **Read before write.** Never edit a file you have not read this session.
2. **Measure before you cite.** This package's own docs have been confidently
   wrong about countable things more than once — "five renderers" (six), "four
   automation pedals" (six), "278 tests" (493), "493 tests" (715). If a document
   disagrees with a test run, the test run wins and the document is wrong.
3. **Check the lane.** If the change needs lane C or D, stop and ask.

## The invariants

`tests/test_safety.py` holds 15 assertions that are fixed points. If a change
breaks one, **fix the change, not the test.** They are documented in
`xobpm/CLAUDE.md` and encoded as requirements in `policy/policy.json`.

The short form: mutation fails closed, a frame is never partially executed,
never `shell=True`, JSON patches are emitted and not applied, ranges are strict,
refuse rather than truncate, pedals are independent.

## Running the checks

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
export XOBPM_WORKSPACE=/home/cable/projects/binbags

uv run python -m pytest -q      # whole suite
uv run ruff check .             # must be clean
```

`XOBPM_WORKSPACE` is currently required: `paths._MARKERS` encodes a directory
layout the workspace has moved away from, so auto-detection always fails here.
That is a known defect, recorded in `docs/SIGNATURE-LAYER.md` — and it is not a
find-and-replace fix, because `is_inside_workspace` is a security boundary and
widening the markers widens it.

Use `uv run python -m pytest`, not bare `uv run pytest`. Console-script shebangs
elsewhere in the workspace were baked against paths that no longer exist, and
the `-m` form is the convention that works everywhere.

## Adding a component

Each of these touches several layers; skipping one leaves a silent gap.

**A binding kind:** dataclass in `binding.py` (`default_mutates` / `render` /
`to_dict`) → register in `_BINDING_TYPES` and `binding_from_dict` →
`emit.actions_for` → `run._run_action` → assert its `default_mutates` in
`test_safety.py`.

**A sweep shape:** class in `sweep.py` (`values` / `to_dict` / `render`) →
`sweep_from_dict` → `chain.parse_value` → a round-trip case in `test_sweep.py`.

**A harvest adapter:** module in `harvest/` returning a `Rack`, registered in
`ADAPTERS`. Must accept a pre-read payload so tests can drive it from a fixture,
validate the payload rather than the exit code, and set `mutates` from the
catalog.

**An emit target:** function in `emit.py`, registered in `EMITTERS`. Raise
`EmitError` naming the board when no pedal matches; never emit an empty document.

**A policy requirement:** entry in `policy/policy.json` with claims citing a
file and, where it is about behaviour, a `module:symbol`. The validator resolves
every citation, so a requirement that cites something absent fails the suite.

## Commits

Conventional commits with a scope: `feat(xobpm):`, `fix(xobpm):`,
`docs(xobpm):`, `test(xobpm):`. Stage explicit paths. Propose the plan and the
message first and wait for approval — lane C is held.

A fixture refresh gets its own commit saying so, because a silently refreshed
fixture hides a breaking change upstream.

## Dependencies

The package is stdlib-only apart from numpy. **Adding a runtime dependency is an
operator decision, not a fix** — including a test-time plugin. MIT-compatible
licences only; no GPL, AGPL, or field-of-use restrictions. See NOTICE.
