---
name: theme-migration
description: Conduct a gated, interview-first migration of a codebase's visual theme and its reference vocabulary (design tokens, CSS/DOM class names, symbol names, doc cross-references, git refs). Interviews the operator in fixed rounds before any edit, writes a signed-off THEME-SPEC.md, then executes in independently-verifiable stages. Reads the codebase through a measured DAW/signal-path frame — length (1D), range (2D), depth (3D) — so scope, blast radius and contrast are numbers, not impressions. Use for "custom theme", "theme migration", "rename the refs", "design tokens", "restyle the UI", or any rename sweep whose blast radius is not already known.
---

# theme-migration

A migration that touches naming and colour touches *every* reader of the code —
human and machine — and has no test that fails when it goes wrong. This skill
supplies the missing instrument: it converts "does this feel cohesive" into
quantities, and it refuses to edit anything until the operator has said, in
writing, what the target is.

---

## 0. The binding rule — read this before using any term below

This skill reads a codebase through audio/DSP vocabulary. That frame is a
**measuring instrument, not decoration.**

> **Every audio term in this file must resolve to a number produced by a command
> in this file. A term that cannot is dropped, and you say the plain thing
> instead.**

This is the operator's own criterion, stated in their idiom: a signal at 99% wet
has stopped referencing its dry input and is *slop* — the output becomes
"irrelevant and ambiguous". A metaphor with no measurement behind it is a 99%-wet
metaphor. Keep the mix around 45%: the frame guides where to point the probe;
the number is what you report.

**Never** write "this module feels reverberant", "the palette is warm", "high
resonance in this area". **Do** write "depth=4 hops, 11 files in the transitive
closure (`theme_probe.py depth`)", "ΔL\*=62, contrast 8.1:1", "range spans 3
octaves of the declared band".

---

## 1. What this skill adds on top of Read/Grep/Bash

Read, Grep and Bash surface **facts**. They do not surface **dimension** — and
almost every bad theme/rename decision is a dimension error, not a fact error.

| dim | audio term | what it measures in code | probe |
|---|---|---|---|
| **1D — length** | signal length | literal counts: bytes, lines, chars, selector count, frontmatter budget | `theme_probe.py length` |
| **2D — range** | frequency range / spectrum | the span a set of values occupies: luminance extent, hue spread, contrast matrix, value distribution across a declared band | `theme_probe.py range` |
| **3D — depth** | ping-pong delay tail / reverb decay | how far a change propagates: hop-by-hop reference chase until the frontier goes quiet | `theme_probe.py depth` |

### The depth probe, stated literally

A ping-pong delay bounces a signal L→R→L, each repeat quieter, and the number of
repeats before it falls under the noise floor tells you the decay time. The code
analogue is exact and executable:

1. Start with one symbol (a token name, a class name, a knob name).
2. **Hop 1** — grep it; collect every file that names it.
3. **Hop 2** — for each of those files, grep the *identifiers they export* that
   the hop-1 match participates in; collect the files naming those.
4. Repeat. Each hop is a repeat; **new files added per hop is the feedback
   coefficient.**
5. Stop when a hop adds nothing new — that is the noise floor.

Report `depth = hop count`, `tail = |transitive closure|`, `predelay = hops
before the first file outside the starting file's own directory`. A symbol with
`predelay ≥ 2` is insulated and cheap to rename. A symbol with `predelay = 0`
and a long tail is a load-bearing ref — it needs the full interview, not a sweep.

### Colour as a second modality — the honest bridge

You cannot see colour in a terminal. You **can** compute it, and you can render
it for the operator who can.

- **You** compute: WCAG contrast ratio, CIE L\* (perceptual lightness), hue
  angle, ΔE between neighbours. These are numbers; treat them like any other
  measurement.
- **The operator** sees: publish a swatch page as an Artifact (every proposed
  token rendered at real size, in both light and dark, with its contrast ratio
  printed beside it). Do this **before** asking Round 1's questions — a palette
  question answered against rendered swatches is worth more than one answered
  against hex strings.

This is the whole "added modality" claim, kept truthful: you gain
*colorimetric* context; the operator gains *visual* context; neither pretends to
be the other.

---

## 2. Build the instrument first

Before Round 0, create `scripts/theme_probe.py` — a real, reviewable script in
the repo, not ad-hoc shell. (Repo convention: `scripts/refresh_fixtures.py`,
`scripts/dev-loop.sh` already live there. Workspace rule: prefer `Write` over
heredocs.)

Required subcommands, stdlib only, JSON to stdout, one record per invocation:

```
theme_probe.py length <path>...     # 1D: bytes, lines, chars, longest line,
                                    #     selector/token/literal counts
theme_probe.py range [--css PATH]   # 2D: every colour literal + token, with
                                    #     L*, hue, and a full contrast matrix
                                    #     against declared background roles
theme_probe.py depth <symbol>       # 3D: hop-by-hop chase; emits
                                    #     {depth, tail, predelay, per_hop[]}
```

Rules it must obey:

- **Report `unmeasured` with a reason; never guess and never silently omit.**
  (Workspace probe convention — `system/probes/`.)
- Deterministic. No network. No writes outside stdout.
- Exit 0 on a clean measurement, 3 on `unmeasured`, 2 on bad input.

The probe is the deliverable that makes every later claim checkable. If you skip
it, every number in your report is an assertion.

---

## 3. Interview protocol — hard gate

> **You may not edit a single source file until Round 4 closes and the operator
> signs off on `THEME-SPEC.md`.** Building `theme_probe.py`, running probes, and
> publishing the swatch Artifact are the only actions permitted before then.

Rules for every round:

- **One round per turn.** Ask, then **STOP**. Do not pre-answer, do not chain
  rounds, do not "assume for now and confirm later".
- **Maximum 4 questions per round** (AskUserQuestion's cap).
- **Every question carries measured context.** Never ask a blank question. Put
  the current measured value in the option `description`, and use the `preview`
  field for anything the operator should compare side by side (swatch blocks,
  before/after selector names, ASCII layout).
- **If an answer changes an earlier round's premise, re-open that round.** Say so
  plainly; do not paper over it.
- Record every answer verbatim in `THEME-SPEC.md` as you go.

### Round 0 — Scope pin (never skip; never infer)

Both words in "theme and refs" are ambiguous, and the readings imply disjoint
file sets. Settle this first.

Ask:

1. **"Theme" means:** visual/design tokens (colour, type, spacing) · the
   semantic-vocabulary theme (the naming *idiom* the codebase speaks in) · both,
   as one system.
2. **"Refs" means:** naming refs (token names, CSS classes, symbol names) · git
   refs (branches/tags) · doc cross-references (CLAUDE.md/AGENTS.md/README
   citations) · a named combination.
3. **Surfaces in scope** (multi-select) — enumerate the actual measured surfaces
   with their sizes, not a generic list.
4. **Compatibility bar:** must the old names keep working (alias layer) · hard
   cutover · deprecate-then-remove across two steps.

Do not proceed on a partial answer to Q1 or Q2.

### Round 1 — Palette & intent

Publish the swatch Artifact **first**. Then ask about: the anchor (keep current
palette / re-derive from one seed / import an external one), the light/dark
posture, the contrast floor (AA 4.5:1 / AAA 7:1 / explicit per-role), and what
the theme is *for* — mood is a legitimate answer here, and you record it verbatim
rather than translating it.

### Round 2 — Naming refs & tier discipline

Ask about: the token tier scheme (this repo already runs palette→role, two tiers
— confirm, extend, or replace), the naming grammar (`--<ns>-<role>-<variant>`
vs. flat), the namespace prefix, and whether class-name refs move in the same
pass or a later one.

### Round 3 — Blast radius & stage order

Present the **measured** `depth` output per candidate ref. Ask which stages run,
in what order, and which are deferred. Surface any ref whose `predelay = 0` and
`tail > 10` individually — those are the ones that break things.

### Round 4 — Verification bar

Ask what "done" means, concretely: which checks must be green, whether a visual
diff is required, whether a new anti-drift test is required (default: **yes**,
see §6), and what the rollback trigger is.

### Close: `THEME-SPEC.md`

Write it to `docs/THEME-SPEC.md`. It must contain: every answer verbatim, the
full token table (old → new, with contrast numbers), the stage plan with per-stage
verification commands, the measured baseline, and an explicit **rollback**
section. Then ask for sign-off in one line and **STOP**.

---

## 4. Embedded discipline — non-negotiable

These override convenience, speed, and your own judgment about what is obviously
fine.

| # | rule | why |
|---|---|---|
| D1 | **Measure before you cite.** Never quote a count from a doc — including this file — without re-running the command. Every number here is dated and drifts. | This repo has been confidently wrong about countable things repeatedly ("five renderers"→six, "278 tests"→493→692). |
| D2 | **Baseline first.** Record `pytest -q` and `ruff check .` output *before* the first edit. If your change moves those numbers, that is signal, not noise. | A migration with no baseline cannot prove it broke nothing. |
| D3 | **Fail-first tests.** A regression test must be *demonstrated failing* against current code before the fix. A test green both before and after proves nothing. | Exactly how the `_int_param` gap shipped green here. |
| D4 | **Done means a passing run**, never intent. Do not mark a stage complete on "applied the edit". | |
| D5 | **Explicit paths only** for `git add`. Never `git add -A` / `git add .`. | |
| D6 | **No git writes** — commit, push, branch switch, merge, ref rename — without explicit per-action operator approval. Renaming a git ref that is `origin/HEAD` is destructive and needs its own confirmation. | |
| D7 | **Never write into any `.claude/` path.** Stage to a sibling path and hand the operator a bare `cp`. If a hook denies you, **surface the denial in the turn and stop** — never rename around it, never use a different tool to reach the same target, never delegate it. | A denial converts a private action into a visible one; that is the safety property. |
| D8 | **`uv run` for all Python.** Prefix `unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"`. Never bare `pip`/`python`. | `uv` cannot write `~/.cache/uv` under the sandbox. |
| D9 | **One stage per commit-sized unit**, each independently verifiable and independently revertible. No stage may depend on a later stage to be correct. | |
| D10 | **Report faithfully.** If a check fails, paste the output. If a stage was skipped, say so and why. Never widen or narrow the agreed scope silently. | |
| D11 | **Backup before the first mechanical sweep**: confirm a clean tree or a stashed/branched snapshot exists, and say which. A sweep with no restore point is not authorised. | |

---

## 5. Execution — divide and conquer

Five stages. **Stages 1-2 are purely additive and cannot break anything**; that
is deliberate, so the risky work starts from a green, already-verified base.

| stage | does | touches | risk | verify |
|---|---|---|---|---|
| **S1 — Palette** | Add the new palette tier alongside the old. Change no consumer. | one token block | none | `theme_probe.py range` — contrast floor met for every role pair |
| **S2 — Roles** | Add/rename the role tier, each new role aliasing the old value. Change no consumer. | same block | none | old and new roles resolve to identical computed values |
| **S3 — Call sites** | Mechanically repoint consumers to the new roles. Retire escaped literals. | CSS rules, JS, templates | **medium** | zero remaining literals outside the token block; full suite green |
| **S4 — Naming refs** | Rename classes/symbols per the Round-2 grammar. One ref per unit; `predelay=0` refs get their own unit. | broad | **high** | per-ref `depth` tail fully covered; suite green after *each* ref |
| **S5 — Doc & git refs** | Update doc cross-references; git ref changes **only** with per-action approval (D6). | docs, `.git` | **high** | every doc path resolves (`ls`); `git branch -a` matches the spec |

Sequencing rules:

- **S1 and S2 must both be green before S3 begins.** If S3 goes wrong you revert
  one mechanical sweep, not a redesign.
- **Never mix a value change with a name change in the same unit.** If both
  happen at once, a broken render has two candidate causes and you cannot bisect.
  This is the single most common way this migration class fails.
- **S4 is per-ref, not per-sweep.** Run the suite after each ref. A batch rename
  that goes red tells you nothing about which ref did it.
- Deferred stages stay listed in `THEME-SPEC.md` with the reason — never dropped
  silently (D10).

---

## 6. Verification — cohesive, efficient, and visible in the UI/UX

Three claims, three instruments. A claim with no instrument is not made.

**Cohesive** — the token graph is closed and tiered.
- Zero colour/spacing/type literals outside the token block (`theme_probe.py range`).
- Every role resolves to a palette entry; no role resolves to another role's role
  (tier inversion).
- No orphan tokens (declared, never referenced) and no undeclared `var(--…)`.

**Efficient** — the migration did not inflate the surface.
- 1D deltas reported for every touched file: bytes, lines, selector count, token
  count, before → after. Growth is allowed; **unreported** growth is not.
- Consumer count per token should fall or hold, never rise — a rising count means
  the tier collapsed.

**Visible in the UI/UX layer** — the part that is not a text diff.
- Publish a **before/after Artifact**: both palettes rendered at real size, every
  role in situ, contrast ratio printed beside each pair, in light and dark. This
  is the deliverable the operator actually reviews.
- Contrast floor from Round 1 met by **every** foreground/background role pair —
  report the matrix, not a summary.
- Every interactive state present in the after-render: hover, focus-visible,
  disabled, error. A theme that only styles the resting state is half a theme,
  and it is invisible in a text diff.

**Extend the existing seam, don't invent one.** `tests/test_studio.py:565-605`
already asserts that `studio.js` hardcodes no knob bound from `automation.py`,
after five real drift incidents. Add the theme guard in the same file, in the
same shape:

> no colour/spacing literal appears outside the token block — the token block is
> the single source of truth, exactly as `automation.py` is for knob bounds.

Write it fail-first (D3): demonstrate it catching a deliberately planted literal
before you trust it.

---

## 7. Anti-slop guards

Stop and re-check if any of these is true:

- You used an audio term and cannot name the command that produced its number
  (§0).
- You are about to edit a source file and `THEME-SPEC.md` is unsigned (§3).
- A rename is proceeding without its `depth` measured (§5, S4).
- You are changing a value and a name in the same unit (§5).
- You are reporting "looks consistent" / "should be fine" / "cohesive now"
  without a matrix, a count, or a rendered Artifact behind it (§6).
- You are citing a number from a doc you did not re-measure this session (D1).
- A hook denied you and you are considering another route (D7) — the correct
  next action is to report the denial and stop.

---

## Baseline — measured 2026-08-24 in `code/project/repo/xobpm`

Illustrative only. **Re-measure; do not cite.** (D1)

```
studio.css              12,795 B · 17 custom props · two tiers (--sunrise-* → --sr-*)
colour literals         11 occurrences / 10 distinct in studio.css; 0 elsewhere in the repo
escaped literals        4 outside the token system (#ff9d85, rgba(0,0,0,0.2), #000, #8c2a1e)
CSS class selectors     44
live token precedent    --angle, set from studio.js:123 (data → visual dimension already exists)
leaked ref              studio.js:451 inlines var(--sr-highlight)
vocabularies            19 SEMANTIC_RULES descriptors · 10 unit= kinds · 6 pedals · 44 selectors
git refs                codex/cloud (default, = origin/HEAD) · feat/intent-resolver · main · 0 tags
existing guard          tests/test_studio.py:565-605
suite                   692 passed, 0 failed · ruff clean
```

Re-measure with:

```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
uv run python scripts/theme_probe.py range
uv run python scripts/theme_probe.py length xobpm/studio/studio.css xobpm/studio/studio.js
uv run python -m pytest -q && uv run ruff check .
```
