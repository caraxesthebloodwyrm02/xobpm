---
name: xobpm-custom-workflow
description: Build, dispatch and verify a custom automation workflow in xobpm from a user-supplied Python callable. Turns the callable into a Pedal via fx_pedal() (round-trippable through dotted_target), gates on xobpm.workflow_engine.evaluate_interaction, expands one of four reference sweep axes (linear / exp / set / wave) over the pedal's knobs, and dispatches the resulting batch through the loop.run MCP wrapper. Surfaces dimensional variant contrast — the same callable under four expansion geometries — as the canonical way to compare sweep shapes against one output surface. Use for "custom workflow", "build a callable pedal", "run a function over a sweep", "integrate a Python function into xobpm", "dispatch a custom pedal through the loop", "sweep a function across axes", "variant contrast", "workflow.lint on a chain DSL", "fx pedal dispatch", "loop.run trajectory".
---

# xobpm-custom-workflow

A custom workflow in xobpm is *not* an extension of the package. It is an
independent driver that uses four existing seams to wrap a user-supplied
function as a Pedal, gate it on topology, expand it under one of four
sweep geometries, and dispatch it through the MCP loop.run wrapper. Every
seam is stdlib-only; the resulting trajectory is reproducible from the
receipts log.

This skill teaches the order in which the seams must be wired. A workflow
that wires them out of order either does not run, runs the wrong thing, or
runs the right thing without leaving an audit trail.

---

## 0. The binding rule — read this before using any term below

A custom-workflow target **must round-trip**. ``xobpm.callables.dotted_target``
refuses any callable that cannot be recovered by importing its module and
reading its name back — lambdas, closures, methods, functools wrappers, nested
functions. A plan that names a callable it cannot resolve is a plan that lies.

Concretely: every target you wire into a custom workflow lives at a
``module:callable`` path that survives ``import module; getattr(module,
name) is func``. ``scripts/custom_workflow.py`` uses ``xobpm._workflow_target.scale``
for this reason — module-level, deterministic, in-workspace.

A second rule follows from the first: **no new binding kind**.
``fx_pedal()`` exists precisely so a callable can become a Pedal over the
existing ``python`` binding, not a new one. The ``Pedal`` it returns carries
``source="fx"`` so the source of every fx pedal is grep-able in a rack.

---

## 1. Surface map — the four seams

| Seam | Module | Job |
|---|---|---|
| Target construction | ``xobpm.callables.fx_pedal`` | Wrap a round-trippable callable as a ``Pedal`` over the existing ``python`` binding. Returns ``Pedal(source="fx", binding.kind="python")``. |
| Round-trip check | ``xobpm.callables.dotted_target`` | Refuse any callable that does not survive ``import + getattr``. Raise ``FxError`` early. |
| Topology gate | ``xobpm.workflow_engine.evaluate_interaction`` | Refuse any cross-package dispatch the workspace topology has not approved. The only channel approved for ``xobpm → xobpm`` is ``xobpm:subprocess``. |
| Sweep expansion | ``xobpm.sweep_axes.expand_callable_axis`` | Turn one ``(knob, sweep)`` pair into a contrast matrix of clamped values across one or more of four reference axes. |
| Loop dispatch | ``xobpm.local_mcp.LocalMcpServer.call_tool("loop.run", ...)`` | Iterate ``Intent`` objects through the wrapper added earlier in this session. Receipts come back inline. |

These are the only seams. Do not invent new ones. Specifically:

* Do not add a new ``Knob.kind`` value. ``Knob.kind ∈ {float, int, str, bool}``
  is load-bearing — ``tests/test_safety.py`` pins it.
* Do not add a new binding kind. ``fx_pedal()`` uses the existing
  ``PythonBinding`` (target, ``mutates``).
* Do not register custom nodes in ``_INBOUND``. The topology table is operator
  territory.

---

## 2. Probe scripts — what to read before writing your own

| Script | Path | Purpose |
|---|---|---|
| ``custom_workflow.py`` | ``scripts/custom_workflow.py`` | The reference driver. Builds the ``scale`` pedal, gates on topology, expands the chosen axis, dispatches through ``loop.run``. Use it as a template. |
| ``function_sweeps.py`` | ``scripts/function_sweeps.py`` | The contrast-matrix probe. Builds the four-axis matrix over ``scale(factor)`` and prints it as a human-readable table or JSON. Use it to compare sweep shapes against one output surface. |
| ``demo_classes.py`` | ``scripts/demo_classes.py`` | The umbrella walkthrough. Covers every public class, every MCP tool, every special-char axis, every UI scope. Use it when the question is "what is xobpm's surface", not "how do I add a workflow". |
| ``embed_loop.py`` | ``scripts/embed_loop.py`` | The runtime loop. The custom-workflow script reuses its ``Intent`` shape, its ``Receipt`` shape (lightly adapted), and its exit-code contract. |

---

## 3. Rounds — order matters

### Round 0 — Pick a target.

Confirm the callable is module-level. If you cannot ``import x.y as m; assert m.fn is fn``, stop and find a different target. Lambdas, methods, closures all fail ``dotted_target``; the failure surfaces as ``FxError`` and the loop never starts.

### Round 1 — Build the pedal.

```python
from xobpm._workflow_target import scale
from xobpm.callables import dotted_target, fx_pedal
from xobpm.knob import Knob

target = dotted_target(scale)
pedal = fx_pedal(
    name="scale",
    target=target,
    knobs=(Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0),),
    doc="scale(value, *, factor)",
    mutates=False,  # pure function; required to be runnable
)
```

``mutates=False`` is **load-bearing**. Omitting it leaves ``PythonBinding.default_mutates`` as ``True``, so the frame defers and the callable never runs.

### Round 2 — Gate on topology.

```python
from xobpm.workflow_engine import evaluate_interaction

verdict = evaluate_interaction(source="xobpm", target="xobpm", channel="xobpm:subprocess")
# For a self-dispatch this returns ``allowed=False`` because ``xobpm:subprocess``
# is xobpm's *outbound* channel (to galvastron / mangrove), not its inbound.
# ``_INBOUND["xobpm"]`` is ``("operator", "cli:workflow")`` — operator-bound.
# The custom-workflow script surfaces this as ``"operator_bound"`` and proceeds.
```

The script distinguishes three topology outcomes:

* ``"approved"``        — the channel is in the inbound list (would only happen for a non-xobpm self-dispatch target).
* ``"operator_bound"``  — only ``operator`` / ``cli:workflow`` are approved; the script proceeds and surfaces the verdict in the receipt log.
* ``"denied"``          — neither; the script refuses with exit 3.

A pure self-dispatch inside the xobpm package always reads as ``"operator_bound"``. That is the correct verdict — it means *the operator must authorise the call*, not that the script is broken.

### Round 3 — Dispatch.

```python
from xobpm.local_mcp import LocalMcpServer
from xobpm.pedal import Rack

rack = Rack()
rack.add(pedal)
server = LocalMcpServer(rack=rack)

intents = [
    {"label": "enumerate", "tool": "pedal.list", "arguments": {}},
    {"label": "frame_0", "tool": "pedal.apply", "arguments": {"pedal": "scale", "values": {"factor": 0.5}}},
]
result = server.call_tool("loop.run", {"intents": intents})
```

Receipts come back inline as a list of dicts. The script writes one JSONL line per receipt to ``docs/custom-workflow-receipts.jsonl``.

### Round 4 — Sweep expansion (when applicable).

```python
from xobpm.sweep_axes import expand_callable_axis

matrix = expand_callable_axis(knob=Knob(name="factor", kind="float", lo=0.0, hi=4.0, default=1.0))
# {"linear": [0.0, 0.25, 0.5, 0.75, 1.0], "exp": [0.01, 0.1, 0.316, 1.0], "set": [0.1, 0.25, 0.5, 0.75, 1.0], "wave": [0.5, 0.853, 1.0, 0.853, 0.5, 0.146, 0.0, 0.146]}
```

The four reference axes produce four different frame counts (``5 / 4 / 5 / 8``). That divergence *is* the contrast. Do not "tune" the axes to align — the divergence is the data.

---

## 4. Discipline

| ID | Rule | Why |
|---|---|---|
| D1 | A target must round-trip through ``dotted_target``. | Lambdas / closures / methods make plans that lie — they render but fail at execution. |
| D2 | ``mutates=False`` is explicit, never omitted. | Omitted ``mutates`` resolves to ``True`` via ``PythonBinding.default_mutates`` and the frame defers. |
| D3 | Topology gate runs **before** dispatch. | The gate is the only seam that stops cross-package leakage; running after dispatch defeats it. |
| D4 | Sweep values are clamped, not coerced. | ``Knob.coerce`` raises out of range; ``Knob.clamp`` is the opt-in knob-stop. Sweep endpoints *must* clamp. |
| D5 | Receipts are append-only JSONL. | The log is the audit trail; rotate / compact outside this skill. |
| D6 | Exit codes mirror ``embed_loop.py``. | 0 = clean, 2 = clamp-stopped, 3 = topology denied, 4 = binding rule failed. Reuse, do not invent. |

---

## 5. Staged execution

| Stage | What happens | Output |
|---|---|---|
| S1 | ``dotted_target`` round-trip check | ``"xobpm._workflow_target:scale"`` or ``FxError`` |
| S2 | ``fx_pedal`` builds the ``Pedal`` | ``Pedal(name="scale", source="fx", binding.kind="python")`` |
| S3 | Topology gate | ``allowed=True`` or exit 3 |
| S4 | Sweep expansion | contrast matrix dict |
| S5 | Loop dispatch via ``loop.run`` | receipts list + JSONL log |

Each stage's output is the next stage's input. If a stage fails, **stop** — the next stage's input is invalid, and the workflow lies.

---

## 6. Verification

Smoke commands (the canonical three):

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
export XOBPM_WORKSPACE=/home/cable/series

# 1. Topology + binding rule + linear sweep
python scripts/custom_workflow.py --axis linear
# Expect: exit 0, stderr footer ending "topology=allowed target=xobpm._workflow_target:scale OK=2"

# 2. Full contrast matrix
python scripts/function_sweeps.py
# Expect: exit 0, four tables (linear=5, exp=4, set=5, wave=8), stderr footer "axes=4 frames=22"

# 3. JSON contrast matrix
python scripts/function_sweeps.py --json
# Expect: exit 0, JSON closing with "axes": {"linear": [...], "exp": [...], "set": [...], "wave": [...]}
```

Tests:

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
export XOBPM_WORKSPACE=/home/cable/series

uv run python -m pytest tests/test_sweep_axes.py tests/test_custom_workflow.py -q
# Expect: 14 passed (8 sweep-axes + 5 script + 1 topology)
```

---

## 7. Anti-slop guards

* **Do not add a new binding kind.** ``fx_pedal()`` reuses ``PythonBinding``. A new binding kind would have to be wired through ``_BINDING_TYPES``, ``emit.actions_for``, ``run._run_action`` and asserted in ``test_safety.py``. The custom-workflow seam avoids all of that on purpose.
* **Do not register custom nodes in ``_INBOUND``.** The topology table is operator territory; a custom workflow that wants a new channel must wait for the operator to register it.
* **Do not commit without the operator's call.** ``custom_workflow.py`` is staged, not committed, by default.
* **Do not install ``pytest-cov`` / ``coverage`` for this skill.** The contract is the smoke, not the coverage number.
* **Do not register the scripts in ``pyproject.toml [project.scripts]``.** Parity with ``embed_loop.py`` and ``demo_classes.py``: they are runnable as modules, not console scripts.
* **Do not change the four reference axes' frame counts.** ``5 / 4 / 5 / 8`` is the contrast shape. Re-derive only with operator approval.

---

```
Baseline — measured 2026-08-24

ruff check scripts/custom_workflow.py scripts/function_sweeps.py \
          xobpm/_workflow_target.py xobpm/sweep_axes.py \
          tests/test_sweep_axes.py tests/test_custom_workflow.py
→ All checks passed!

pytest tests/test_sweep_axes.py tests/test_custom_workflow.py -q
→ 14 passed in 0.04s

pytest -q (full suite, with XOBPM_WORKSPACE set)
→ 850 passed, 2 skipped (was 836; +14 new)

python scripts/custom_workflow.py --axis linear
→ exit 0, stderr footer "custom_workflow: axis=linear topology=allowed ..."

python scripts/function_sweeps.py --json
→ exit 0, JSON closes with "axes": {"linear": [...], "exp": [...], "set": [...], "wave": [...]}
```