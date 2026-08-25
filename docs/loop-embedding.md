# Loop Embedding — Candidate

The runtime `/loop` invokes an automation surface. This document matches one
candidate shape to that requirement and defines what the embedding does,
what it does not do, and how its success is checkable.

> **Status:** candidate. One shape, not the only shape. Refine it by reading
> the receipts at `docs/loop-receipts.jsonl` after a run.

---

## What the embedding is

`scripts/embed_loop.py` is a small, stdlib-only driver that:

1. **Picks** an `Intent` from a bounded queue (the default trajectory covers
   read-only introspection, schema lookup, lint outcomes, classifier
   pre-flight, mutating apply, chain expansion, and metrics).
2. **Classifies** every iteration through
   `xobpm.governance.PatternClassifier`. The classifier is the same engine the
   MCP server gates on — one source of truth, not two.
3. **Routes** by verdict:
   - `ALLOW_SAFE` → dispatch via `xobpm.local_mcp.LocalMcpServer.call_tool`.
   - `HITL_REQUIRED` → capture a rollback token, queue the verdict, mark the
     receipt `HITL_PENDING`, do not call the tool.
   - `DENY_UNSAFE` → record the verdict, stop the loop immediately. The loop
     will not advance under adversarial intent; that is the safety property.
4. **Records** a one-line JSON receipt per iteration. The receipts log is the
   audit trail; reproduce any iteration from its line.

The loop is host-owned — the embedding does not own cadence. A
`ScheduleWakeup` invocation, a Bash `while`, an in-process driver, an external
scheduler can all drive `run(...)` with the same behaviour. The embedding is
the contract; the loop is the clock.

---

## What the embedding is not

- It is **not** an autonomous actor. Each iteration is a discrete unit with
  a discrete verdict; there is no chained-reasoning across iterations.
- It is **not** a long-running daemon. It exits after `max_iterations` or
  on `DENY_UNSAFE`. Whatever restarts it owns the cadence.
- It does **not** own persistence. Receipts are append-only JSONL; nothing
  in here compacts or rotates them.

---

## The checkable condition

A run of `python scripts/embed_loop.py --iterations 8` produces:

- A `docs/loop-receipts.jsonl` file with one JSON record per iteration.
- Each record carries `iteration`, `label`, `tool`, `verdict`,
  `reversibility`, `tool_status`, `duration_ms`, `call_id`,
  `rollback_token_id`, and (for stops) a `notes` line.
- Exit code `0` if the budget finished cleanly, `2` if the loop stopped on a
  `DENY_UNSAFE` verdict.

The condition the runtime can check from inside the session:

> **`exit == 0` AND `len(receipts) == iterations` AND every receipt has a
> non-empty `call_id` AND every receipt's `tool_status` ∈
> `{OK, INVALID_PARAMS, BIND_ERROR, COERCE_ERROR, HITL_PENDING, PARSE_ERROR,
> DENY_BLOCKED, OUT_OF_RANGE, TYPE_ERROR, DOMAIN_ERROR, UNKNOWN_TOOL,
> UNKNOWN_PEDAL, DENIED}`.**

If that holds, the embedding is wired and producing receipts against the
real Rack. If any field is missing, the loop is lying about something.

---

## Why this shape

Three load-bearing choices, each named:

### 1. The classifier sits *outside* the MCP server call.

`LocalMcpServer.call_tool` already pre-classifies mutating routes, but the
embedding also classifies every iteration up-front. The double-check is not
redundancy — it is the loop's only chance to *stop* before the tool runs. The
server's classification protects state inside the request; the embedding's
classification protects the loop's continuation. Different seams, different
jobs.

### 2. The receipts are append-only and self-describing.

No schema file, no migration code. A receipt is what it is. Downstream
analyses can grep `tool_status="DENY_BLOCKED"` or `reversibility="HITL_REQUIRED"`
without parsing anything else. The log is the deliverable; a tool that
cannot reproduce from it is a tool with a hidden dependency.

### 3. The default intent queue is a trajectory, not a test fixture.

It is a *plausible* path through the rack — describe, lint, classify, apply,
expand, metrics — not a unit test disguised as one. The unit test lives in
`tests/test_local_mcp.py`. The default trajectory exists to exercise the
real tool surfaces against the real rack, so the loop's first run produces
meaningful receipts.

---

## Iterative development

The "iteratively develop the pipeline shape and constraints" half of the
goal means:

- Each iteration's receipt is a unit of feedback. A change to the route
  table, the binding schema, or the classifier thresholds shows up
  immediately in the next receipt.
- A constraint is something you tighten *because* a receipt was unexpected,
  not because a doc said so. The shape of the constraint comes from the
  failure mode; the strength comes from how often the failure mode repeats.
- The receipts log is the source of truth for "what the loop did". When the
  shape changes, diff the log. When a constraint hardens, the diff is a
  column of values converging, not a paragraph of prose.

---

## How to invoke

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
export XOBPM_WORKSPACE=/home/cable/series

# One bounded run, write receipts to the canonical path
python scripts/embed_loop.py --iterations 8

# Tight loop: 4 iterations, custom log path
python scripts/embed_loop.py --iterations 4 \
    --receipts docs/loop-receipts.short.jsonl

# Surface the summary
python scripts/embed_loop.py --iterations 8 2>&1 | tail -3
```

A `ScheduleWakeup` host loop can invoke this with the same flags; the
embedding has no opinion about how often it fires.