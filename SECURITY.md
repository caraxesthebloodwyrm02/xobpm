# Security posture

**Audience: operator-internal.** These are the constraints binding whoever — or
whatever — operates in this repository. Every claim below cites the file that
implements it, and `xobpm/compliance.py` checks those citations against the
working tree. A claim here that stops being true fails a test.

Measured 2026-08-24. Re-measure before citing.

---

## The threat this package actually has

xobpm reaches into other packages by subprocess and runs things on the
operator's machine. The realistic failure is not an attacker — it is **xobpm
doing something irreversible because a verdict was ambiguous and it guessed
yes**. Every control below is shaped by that.

## Controls

### Mutation fails closed · `R-MUT-01`

`Pedal.effective_mutates` (`xobpm/pedal.py:63`) returns `True` whenever the
answer is not *provably* no. An unknown binding kind mutates. Only `EnvBinding`
and `PhraseBinding` are inherently safe.

The verdict is not xobpm's opinion — for harvested commands it comes from the
catalog that owns them (galvastron's `control-json` carries an explicit
`Mutation` flag) and falls back to "mutates" wherever the catalog is silent.

### A frame is never partially executed · `R-MUT-02`

`run.classify` (`xobpm/run.py:127`) classifies an entire frame before any of it
runs. One mutating pedal defers all of it, and a deferred frame leaves
`actions == []`. There is no partial-execution path, so a deferred plan is
always a plan that has had no effect.

### No shell, ever · `R-EXEC-01`

`argv` is a list at all five `subprocess.run` call sites. `shell=True` appears
nowhere in the package except in two docstrings stating that it is never used.

### The workspace is a boundary · `R-EXEC-02`

`is_inside_workspace` (`xobpm/paths.py:69`) bounds what may be invoked, gating
both the executable (`run.py:247`) and the on-disk location of any Python
callable (`run.py:316`). A module with no `__file__` is a builtin or namespace
package, cannot be located, and is refused rather than assumed safe.

**This is load-bearing.** `paths._MARKERS` decides what "inside" means, so
widening it widens this boundary. Any change there is a security change.

### Configuration patches are emitted, never applied · `R-PATCH-01`

`JsonBinding` renders a patch; an operator applies it. `run._run_action`
returns `skipped` for every binding kind it does not execute.

### Nothing leaves the machine · `R-NET-01`, `R-NET-02`

The only outbound client call in the package is `cli._query_daemon`
(`xobpm/cli.py:572`), whose URL pins the host to a `127.0.0.1` literal in the
f-string — only the path is variable, and it cannot reach the scheme. The API
server binds `127.0.0.1` by default at `api.py:909`, `:921` and `:939`.

Telemetry is off (`.agents/config.json:8`).

Worth stating precisely, because the imprecise version is tempting and wrong:
this is **not** "xobpm makes no network calls." It makes loopback calls. The
property is that nothing it sends can leave the host.

### A refusal must not leak · `R-MEAS-02`

`measure.resolve_inside` checks the workspace boundary *before* checking
existence. Reversed, the error message would answer "does this path exist?" for
any caller who named a path outside the tree. A refusal that leaks the answer is
not a refusal.

---

## Known gaps

Recorded because an unrecorded gap is the dangerous kind.

### The workspace hooks are inert here · `R-HOOK-01`

This package's `.claude/` holds only `settings.local.json` — there is no
`settings.json`, so none of the four workspace `PreToolUse` hooks are registered
for a session rooted in this directory. **`money-tripwire.sh` not firing is the
part that matters.**

A registration is staged at `docs/settings.json.staged`. The agent cannot
install it: `workspace-boundary-check.sh` denies every path containing
`.claude/`, including its own registration file. That denial is the safety
property working, not a bug — and routing around it (a renamed path, a heredoc,
a subagent) is prohibited rather than merely discouraged.

**Operator action:** `cp docs/settings.json.staged .claude/settings.json`

### `workflow_adapter.py` is unbounded and untested

`run_pipeline_workflow` (`xobpm/workflow_adapter.py:12`) shells out **without**
the `is_inside_workspace` check that `run.py` applies. It accepts a
caller-supplied `workflow_script_path` and passes it to `sys.executable`. The
path is checked for existence (`os.path.isfile`) but not for location.

It has zero test coverage — the only module in the package with none.

This is recorded, not fixed: tightening it changes runtime behaviour of the
`xobpm workflow` surface, which is an operator decision rather than a silent
edit.

---

## Reporting

This package is local-only and has no sanctioned public remote (`docs/TASKS.md`
T-4 is open on that question). Report findings directly to the operator. Do not
open a public issue against a repository whose publication status is unresolved.

## Verification

```bash
XOBPM_WORKSPACE=/home/cable/projects/binbags \
  uv run python -m pytest tests/test_compliance.py -q
```

That suite loads `policy/policy.json` and resolves every citation above against
the tree.
