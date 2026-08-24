# Operator onboarding and acknowledgement

A short, ordered path from "cloned this" to "authorised to make lane B changes."
It ends in an acknowledgement that **nothing in this repository can grant to
itself**.

---

## Why an acknowledgement exists at all

xobpm executes things on the operator's machine and reaches into three sibling
packages by subprocess. Most of its safety comes from refusing to act when a
verdict is ambiguous — which only works if the person operating it knows *what
gets refused and why*, or they will read a deferral as a malfunction and reach
for a way around it.

The acknowledgement is that knowledge check. It is not a legal formality and it
is not a click-through.

**It cannot be satisfied by this package.** `Acknowledgement.signed_by`
(`xobpm/compliance.py`) starts empty and nothing in the module writes to it. A
gate that can satisfy its own condition is not a gate. An operator records their
acknowledgement out of band.

---

## Step 1 — Establish the environment

```bash
# Source dev environment configuration (or run setup script)
source scripts/setup_dev_env.sh
uv sync --group dev
```

Or configure inline:
```bash
env -u VIRTUAL_ENV UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache" uv sync --group dev
```

The script initializes `UV_CACHE_DIR` (as `uv` cannot write its default cache under the tool sandbox) and unsets `VIRTUAL_ENV` to prevent interactive shell inheritance. Auto-detection now handles both standalone and parent workspace trees.

## Step 2 — Establish the baseline

```bash
uv run python -m pytest -q      # expect: all pass, 2 skipped
uv run ruff check .             # expect: All checks passed
```

Record what you actually saw. If it disagrees with a number written in any
document here, **the run is right and the document is wrong** — that has
happened repeatedly and is why this instruction exists.

## Step 3 — Verify the policy resolves

```bash
uv run python -m pytest tests/test_compliance.py -q
```

This loads `policy/policy.json` and resolves every citation in it against the
working tree. It is the check that keeps the documents in this repository from
drifting away from the code they describe.

## Step 4 — Read the constraints

In this order:

1. `CONTRIBUTING.md` — the lane model. Which actions are authorised.
2. `SECURITY.md` — the controls, and the two known gaps.
3. `PRIVACY.md` — what is and is not collected.
4. `xobpm/CLAUDE.md` — the package invariants in full.

## Step 5 — Acknowledge

The requirements requiring explicit acknowledgement are listed in
`policy/policy.json` under `acknowledgement.required_ids`:

| ID | What you are acknowledging |
|---|---|
| `R-MUT-01` | Mutation fails closed. A deferral is correct behaviour, not a bug. |
| `R-MUT-02` | A frame is never partially executed. |
| `R-EXEC-01` | Nothing is ever run through a shell. |
| `R-EXEC-02` | The workspace bound is a security boundary; widening it is a security change. |

To record acknowledgement, an operator sets `signed_by`, `signed_at` and
`acknowledged_ids` in `policy/policy.json`. Until then
`Acknowledgement.is_satisfied()` returns `False`, and that is the accurate
state — not a failure to be cleared.

## Step 6 — Know what is still open

Two gaps are recorded rather than fixed. Read them before assuming coverage:

- **The workspace hooks are inert in this package** (`R-HOOK-01`). No
  `settings.json` here means `money-tripwire.sh` does not fire. A registration is
  staged at `docs/settings.json.staged`; installing it is
  `cp docs/settings.json.staged .claude/settings.json`, which only the operator
  can run.
- **`workflow_adapter.py` shells out without the workspace bound** and has no
  test coverage. See SECURITY.md.

---

## What onboarding does not do

It does not grant lane C. Git writes remain held by explicit instruction, and
completing every step above does not change that. The verbatim instruction in
force is *"not yet, only run what's under read-only scope"* — read as gating
lane C, which is what it was answering.
