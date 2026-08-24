# Signature Layer — elemental map, L0→L4

**Measured 2026-08-24.** Every number here was produced by a command in this
session. Re-measure before citing; this file has no authority over a fresh run.

The closing condition for this artifact is **asymmetry**. A symmetric map is an
unfinished map — it means the lens was too coarse to see the imbalance. Where the
counts are lopsided, that lopsidedness is the signal, and each one below is either
a decision waiting to be made or a defect waiting to be named. **The asymmetries
are the stop hook.**

---

## The five layers

| Layer | Name | Elements | State |
|---|---|---|---|
| **L0** | OOTB harness | `read_file` free · `Bash` gated · tool tiers | vendor |
| **L1** | Customization | 4 skills on disk · 6 MCP tools · 6 resources · 3 prompts | partial |
| **L2** | Code | 29 modules · 9,835 lines · 33 test files | green |
| **L3** | Parameterization | knob → sweep → binding → chain → pedal → board | **xobpm is this layer** |
| **L4** | Signature scope | this document | mapping closed |

---

## The three surfaces

xobpm exposes its capability three times over. The counts:

| Surface | Count | File |
|---|---|---|
| CLI subcommands | **12** | `cli.py` (909 lines) |
| API routes | **24** | `api.py` (861 lines) |
| MCP tools / resources / prompts | **6 / 6 / 3** | `mcp_server.py` (593 lines) |

MCP tools: `apparat_classify_call`, `apparat_execute_pipeline`,
`apparat_hitl_decision`, `apparat_rollback`, `apparat_governance_matrix`,
`xobpm_resolve_intent`.

---

## Asymmetry 1 — the surfaces have drifted apart

Cross-surface presence per concept (`cli` / `api` / `mcp`):

| Class | Concepts | Reading |
|---|---|---|
| **CLI-only** | `scan`, `describe`, `pipewire` | The oldest surface. Never lifted to API or MCP. Either deliberate (operator-only) or forgotten. |
| **API+MCP, no CLI** | `boards`, `chain`, `session`, `telemetry`, `health`, `workflow`, `intent`, `classify`, `pipeline`, `matrix`, `rack`, `expand` | **12 concepts** built after the CLI stopped being the growth edge. |
| **API-only** | `recover` | Reachable from exactly one surface. |
| **All three** | `resolve`, `emit`, `run`, `governance`, `hitl`, `rollback`, `mcp`, `frames` | The stable core. |

**The signal:** development moved CLI → API → MCP and never went back. 12 concepts
have no CLI path; 3 have no API path. This is not a bug to fix wholesale — it is a
decision about whether the CLI is a first-class surface or a legacy one. Naming it
is cheaper than letting it drift further.

---

## Asymmetry 2 — module reach is wildly uneven

`api` / `cli` / `mcp` reference counts, plus in-package importers:

| Module | api | cli | mcp | importers | Reading |
|---|---|---|---|---|---|
| `session` | **75** | 0 | 8 | 4 | Heaviest surface presence in the package. Zero CLI reach. |
| `governance` | 17 | 11 | 9 | 4 | **The only module balanced across all three.** |
| `placement` | 15 | 0 | 0 | 2 | API-only by design (`build_studio_rack` adds it; `build_automation_rack` does not). |
| `resolver` | 3 | 3 | 3 | 4 | Perfectly symmetric — and the widest fan-in module. |
| `spatial` | 1 | 0 | **6** | **1** | See Asymmetry 3. |
| `bias` | 4 | 0 | 0 | 2 | API-only. |
| `synthesis` | 0 | 0 | 0 | 3 | **No surface reach at all.** Internal-only. |
| `pos_engine` | 0 | 0 | 0 | 2 | No surface reach. |
| `timeout_gate` | 0 | 0 | 0 | 2 | No surface reach. |

**The signal:** `governance` is the reference shape — a capability that reached all
three surfaces. `session` at 75/0/8 is the opposite: enormous API weight, no CLI
path. Three new modules (`synthesis`, `pos_engine`, `timeout_gate`) are pure
internals feeding `resolver` and surface nowhere, which is coherent — they are
reasoning substrate, not features.

---

## Asymmetry 3 — `spatial.py` is unwired, and the earlier count was a name collision

**Corrected 2026-08-24 during the build pass.** The "6 references in
`mcp_server.py`" reported above were a grep artifact. They refer to the
*automation pedal* named `spatial` — `make_spatial_pedal`,
`build_spatial_expansion_board`, both from `automation.py` — which is a
different thing from the module `xobpm/spatial.py`.

The module's real reach, verified by import search:

| | |
|---|---|
| Lines | 325 |
| In-package importers | **0** (the `__init__.py` line is a bare re-export) |
| Real consumers | **1** — `tests/test_spatial.py` |
| Public surface | `Cell`, `ScanGrid`, `build_grid`, `render_grid`, `validate_grid`, `scan_parallel` |

So it is **tested but unwired**: a grid scanner over `synthesis.Candidate` with
no production caller. That is a cleaner finding than the original — not "named
where it isn't wired" but "built and verified, never connected."

**Two names for two things is the underlying defect.** `spatial` means a DSP
pedal in `automation.py` and a grid scanner in `spatial.py`, and any grep across
the package conflates them. The decision is still the operator's: wire the
scanner, or rename one of the two.

---

## Asymmetry 4 — the catalogue fixtures

Both personal catalogues share one shape: **near-duplicates plus one outlier that
breaks the class.** That is why they are the natural fixture set — it is exactly
the case a naive sampler gets wrong.

**Pictures** (`~/Pictures/chapter-x/`, 14 files). **Re-measured 2026-08-24 by
`xobpm.modality.read_visual` against every file** — the earlier table was
transcribed and had two errors, corrected below.

The catalogue is **three dimension groups, not one**:

| Group | Files | Members |
|---|---|---|
| 604×453 | **10** | Shadow, Panorama, Wispy, Reflection, Haze, Fringe, Duotone, fat-gran, Cluster, california-sunset |
| 720×477 | **3** | Bloom, Starburst, Trails |
| 436×574 | **1** | canvas-gold |

| bpp | File | Group | Structure |
|---|---|---|---|
| 0.1652 | Shadow | 604×453 | single plane |
| 0.3592–0.4484 | Panorama, Wispy, Reflection | 604×453 | gradient-dominant |
| 0.5822–0.6971 | Haze, Fringe, Duotone, fat-gran | 604×453 | two-plane silhouette |
| 0.6659 | Bloom | 720×477 | two-plane silhouette |
| 0.8271–0.9410 | Cluster, california-sunset | 604×453 | boundary detail |
| 0.8806 | Starburst | 720×477 | boundary detail |
| **1.4676** | Trails | 720×477 | occlusion, many depth planes |
| **3.4457** | canvas-gold | 436×574 | **painted — texture, not depth** |

**Two corrections to the earlier reading:**

1. **Bloom is 720×477, not 604×453** (bpp 0.6659, not 0.673). The common group
   holds 10 files, not 11.
2. **The "8.9× depth ratio" compared across groups.** Shadow is 604×453 and
   Trails is 720×477, so that ratio is not like-for-like. Within the 604×453
   group the real spread is Shadow → california-sunset, **5.70×**. The weaker
   claim is the true one.

The second correction is the same error as the painting, one level subtler:
comparing a derived density across inputs that do not share a denominator.
canvas-gold breaks the scale outright — medium must be its own dimension, or a
painting is confidently misclassified as maximum depth. Cluster and Duotone are
one composition from a single session; a range lens must detect that proximity.

Both are now pinned by `tests/test_load_bearing.py`.

**Music** (`~/Music/my_catalogue/`, 9 files, 939 MB). All WAVs 44.1 kHz / 32-bit
float / stereo — mastering-stage, not capture:

| Class | Files | Duration |
|---|---|---|
| Byte-identical duplicates | `web.wav`, `web (1).wav` | 136.4s, both 48,121,956 B |
| Tracks | `001 Scene 1`, `Nostalgiaintro 3`, `Audioslave — Be Yourself (IrfanKabir Remix)` | 198.3 / 298.9 / 331.8s |
| Long-form session | `Trap.wav` | **1489.1s (24.8 min)** |

**Filenames are generated and carry no meaning.** Shape is defined by measured
signature, never by label.

---

## Asymmetry 5 — the skill layer is upstream/downstream, not flat

| Skill | Stages | Scope (own frontmatter) |
|---|---|---|
| `start-group` | 4 | `pre-execution only — the bus produces the execution package; gated-execution runs it` |
| `start-sampling` | 5 | `mapping only — no code written` |
| `gated-execution` | 6 | execution discipline, terminates in **Stage 6 Report** |
| `wardrobe` | 4 | form only, begins at **Stage 1 READ**, names `/gated-execution` Stage 6 as entry |

`gated-execution` and `wardrobe` **compose end-to-end** — 10 stages, seam at 6→7 —
with complementary invariants (*never skip reading* / *never touch content*).
`start-group` sits upstream of both and does not belong in that merge.

**Now machine-checked, not read by hand.** `scripts/skill_binding.py` reads each
skill's own text for its declared position and reports the binding. It assigns
nothing a skill did not claim about itself:

```
──▶  start-group        upstream      4 stages
──▶  start-sampling     upstream      5 stages
  ◆  gated-execution    seam          6 stages
 ◀── WARDROBE           downstream    4 stages
```

Exit 0, `unmeasured: []` — every direction determined from a declaration. The
arithmetic reproduces independently: **6 + 4 = 10, seam at 6→7**, both upstream
skills excluded.

This matters for extension, not just description. **The layer is
upstream/downstream bound, and the direction is a constraint on composition.**
A function extended in this proximity must match the side it is declared on: a
mapping step placed after execution has nothing left to map, and `start-group`
cannot fold into the `gated-execution` × `wardrobe` merge because it hands a
sealed package *in* rather than dressing what comes *out*.

---

## Defects named, not fixed

| # | Defect | Location |
|---|---|---|
| 1 | `_MARKERS = ("CLAUDE.md", "code/project/repo")` — stale layout. Workspace moved to `/home/cable/projects/binbags`, packages to `code/base/repos/`. Auto-detection **always** fails here; suite needs `XOBPM_WORKSPACE`. | `xobpm/paths.py:19`, `:47` |
| 2 | **Two independent `workspace_root()`** with different env vars (`XOBPM_WORKSPACE` vs `SERIES_WORKSPACE_ROOT`) and opposite failure modes (raises vs degrades). | `paths.py:26`, `workflow_engine.py:52` |
| 3 | `spatial.py` built and tested, wired to no production caller. **1** importer (its own test). Name collides with the `spatial` automation pedal. | Asymmetry 3, `docs/TASKS.md` T-9 |
| 4 | Test assertions encode a host that no longer exists (`/home/cable/series`). **Re-measured 2026-08-24: 4 occurrences, not 3.** | `test_security_ruleset.py:35` (was cited as `:34`), `test_interface_parameters.py:86`, `:115`, `:116`, `debug_paths.py:11` |
| 5 | `is_inside_workspace` is a **security boundary** (`run.py:247`, `:316`). Widening `_MARKERS` widens it. Fix 1 cannot be a blind find-replace. | — |

---

## Measured baseline

```
XOBPM_WORKSPACE=/home/cable/projects/binbags uv run python -m pytest -q
    752 passed, 2 skipped in 0.84s      (690 → 715 → 752 across two passes)

uv run ruff check .                     All checks passed
ls tests/test_*.py | wc -l              35
git log --oneline -1                    01a8ac0
```

Growth by pass: **+25** `tests/test_load_bearing.py` (the four load paths),
then **+37** — 35 in `tests/test_compliance.py` plus 2 pinning the
universal-axis guard.

### Verifying the citations in this file

Every `file:line` above is a claim that goes stale the moment the file it names
is edited — and this document has already shipped four stale ones. Two levers
re-check them without reading anything by hand:

```bash
# Which line does a cited symbol actually sit on now?
grep -n "def is_inside_workspace\|_MARKERS\|def workspace_root" xobpm/paths.py

# Does a retired host string still appear anywhere?
grep -rn "home/cable/series" tests/ *.py
```

The second is the one that matters: a defect entry claiming *N* occurrences is
only true until someone fixes one of them, and a count is cheaper to re-derive
than to trust. The policy layer automates exactly this for its own claims —
`policy/policy.json` carries the citation, `xobpm/compliance.py` resolves it, and
`tests/test_compliance.py` fails when it stops resolving. **The defect table
above is not yet under that guard**, which is why it needed a manual re-measure.

**Interactive bench:** the three lenses are published as a live artifact with a
tolerance fader that re-clusters the real records in the browser. The JS port of
`cluster()` was verified against the Python reference at five tolerances
(0.0 / 0.03 / 0.08 / 0.15 / 0.30) on both catalogues — identical groupings and
identical informative-axis sets at every point. A port that drifted from the
reference would make the page lie about the instrument.

Doc drift settled: **493** (TASKS.md, DEBUG_PHASE_PROGRESS.md) is stale; **692**
(theme-migration SKILL.md) was right as a *collected* count. `ruff` is not on
PATH — dev-group only, invoke as `uv run ruff`.

---

## The anchoring constraint — and why it is a method, not a caveat

**The anchoring surface is narrow, the referencing surface is narrower, and the
modal representation criteria are narrowest of all.** Stated with the measured
reach rather than as a disclaimer:

| Modality | Fields read | What they are |
|---|---|---|
| visual | **6** | `width`, `height`, `pixels`, `aspect_ratio`, `bytes`, `bits_per_pixel` |
| audio | **6** | `sample_rate`, `bit_depth`, `channels`, `duration_s`, `encoding`, `bytes` |
| code | **4** | `bytes`, `chars`, `lines`, `longest_line` |

Now the number that matters:

| Overlap | Shared axes |
|---|---|
| visual ∩ audio | **1** — `bytes` |
| visual ∩ code | **1** — `bytes` |
| audio ∩ code | **1** — `bytes` |
| all three | **1** — `bytes` |

Every cross-modal parallel this instrument could draw rests on a **single
field**, and that field is the one field that means something different in each
modality. This is the whole constraint, and it is measurable rather than
philosophical.

### What that produced before it was named

Asked for the distance between an image and a WAV, `proximity.distance` returned
**0.9996** — a confident similarity score computed entirely from `bytes`, where
the actual ratio is **2,447×**. The arithmetic was correct and the answer was
meaningless. A conflicting weight with an arbitrary floor, exactly as described.

The module already refused records with *no* shared axis. It did not refuse
records that were *spuriously* comparable, which is the harder and more
dangerous case: the first returns nothing, the second returns something that
looks like an answer.

### The mitigation, and why it is the tailoring method

`UNIVERSAL_AXES` (`xobpm/proximity.py`) names the axes that exist in every
modality and therefore discriminate between none. When two records come from
different probes and overlap *only* on those, `distance` returns `None` — the
same answer as no shared axis at all, because it is the same situation: no
evidence of similarity.

This is the tailor's discipline rather than the blueprint's. A blueprint asserts
a proportion and forces the material to it. A tailor measures *this* body, states
what the tape can and cannot reach, and cuts to what was actually measured. The
constrained input does not become a reason to produce nothing — it becomes the
declared reach within which the output is trustworthy:

- **Within a modality**, the signature is rich enough to work: six axes separate
  fourteen images into three dimension groups and detect a byte-identical pair.
- **Across modalities**, the instrument declines rather than inventing a
  correspondence. `bits_per_pixel` has no counterpart in a WAV, and pretending
  otherwise is where weights start conflicting.
- **Where the medium itself is undeterminable**, the gap is recorded with its
  reason (`read_visual` refuses to name a medium), so a downstream lens cannot
  read encoded density as depth.

The new output comes from *narrowing correctly*, not from widening the claim.
Three dimension groups, an identical pair, an outlier session, and a painting
that breaks the scale — all of that is genuinely new information extracted from
a deliberately small anchor. What would have destroyed it is the 0.9996.

Pinned by `test_a_universal_axis_alone_does_not_make_records_comparable` and
`test_a_universal_axis_still_counts_within_one_modality` — the second exists
because a guard that also broke same-modality comparison would have traded one
wrong answer for another.

---

## The compliance layer — policy as data (second build pass)

`governance.py` has always implemented policy as **behaviour**: `PatternClassifier`
decides verdicts, `GovernanceLedger` records them, `RollbackToken` carries the
undo. What it never had was a **declarative** form — a machine-readable statement
of the rules that behaviour enforces, checkable against the repository.

That was the narrowest point in the stack, and it is now closed:

| Path | Holds |
|---|---|
| `xobpm/compliance.py` | `Policy`, `Requirement`, `Claim`, `Acknowledgement`, `validate_policy` |
| `policy/policy.json` | **14 requirements, 7 documents, 22 claims** |
| `xobpm/verify_render.py` | Three renderings of one record (X / Y / Z) |
| `tests/test_compliance.py` | 35 tests |

**The anti-drift mechanism.** Every requirement carries claims citing a file
and, where the claim is about behaviour, a `module:symbol`. `validate_policy`
resolves each citation against the working tree. A document that becomes false
fails a test rather than sitting wrong for months — which is the failure mode
this package has demonstrably had ("five renderers" for six, "278 tests" for 493,
"493" for 715).

Three properties, each chosen against a specific failure:

- **Citations are read, never imported.** `_symbol_defined` reads the source for
  a `def`/`class` statement. Importing to verify a citation would give a policy
  file the authority to execute arbitrary code as a side effect of *being
  checked*. Pinned by `test_symbol_check_reads_rather_than_imports`, which cites
  a module that raises at import time.
- **The acknowledgement gate cannot satisfy itself.** `Acknowledgement.signed_by`
  starts empty and nothing in the module writes it. The four API routes are all
  `GET`; there is deliberately no route that signs. A gate reachable over the
  surface it guards is not a gate.
- **A recorded gap is not a failure.** `R-HOOK-01` exists precisely because the
  workspace hooks are *not* registered here. It reports as `unmeasured` with its
  reason. Reporting it as a failure would push toward deleting the requirement to
  get a green run — deleting the only record of the gap.

### What the 2D variant showed that the count could not

Rendering the same verification record three ways surfaced a structural fact
invisible to the 1D summary: in the requirement × file matrix, **`xobpm/run.py`
carries 5 requirements while every other file carries 1–2.** It is the single
most policy-load-bearing file in the package. That is the argument for keeping
all three variants rather than picking one — the question decides the lens.

---

## What was built (2026-08-24 build pass)

Three modules and one test file. Every one lands inside the write-allow list in
`.agents/config.json` (`xobpm/**`, `tests/**`, `docs/**`).

| Path | Tool | Holds |
|---|---|---|
| `xobpm/measure.py` | **write** | `Record`, `MeasureError`, `resolve_inside`. The probe contract as a type. |
| `xobpm/modality.py` | **write** | `read_visual`, `read_audio`, `read_code`, `read_any`. Header readers, stdlib only. |
| `xobpm/proximity.py` | **write** | `distance`, `pairwise`, `cluster`, `summarise`, `informative_axes`. The Y lens. |
| `tests/test_load_bearing.py` | **write** | 25 tests across the four load paths. |
| `xobpm/__init__.py` | **edit** | Three module exports added. |
| `docs/SIGNATURE-LAYER.md` | **edit** | This file — corrections from the build. |

Design decisions worth stating, because each rules out a plausible alternative:

- **Records carry `unmeasured`, always emitted even when empty.** A consumer
  must be able to tell a clean measurement from a probe that forgot to report.
- **`read_visual` refuses to name a medium.** It emits `bits_per_pixel` and
  records the medium question as unmeasured. This is the whole reason the
  discipline exists — the alternative confidently calls an oil painting the
  deepest image in the set.
- **`distance` returns `None` for incomparable records, not `0.0`.** A
  photograph and a WAV share no axis. That is the absence of a measurement, and
  collapsing it into "perfectly similar" is the error the module exists to
  prevent.
- **Headers are parsed, payloads are not decoded.** A WAV's `fmt ` chunk is in
  the first 4 KB; decoding `Trap.wav` would mean holding 525 MB to learn a
  sample rate.
- **Single-member clusters are returned, never dropped.** The outlier is the
  finding.

### Two defects found and fixed, one claim withdrawn

**Constant axes outvoted the informative one.** `distance` averaged every shared
numeric axis. Within a dimension group `width`, `height`, `pixels` and
`aspect_ratio` are identical across every record, so four axes scored 0.0 and
diluted `bits_per_pixel` — the only axis measuring content. Cluster/Duotone
differ by **17.3%** on bpp but scored **5.8%** overall, pulling unrelated frames
under the tolerance.

`informative_axes()` now drops any axis that does not vary across the set, and
`pairwise`/`cluster` restrict to it by default. Audio went from 5 axes to 2 and
its clustering resolved correctly. Agreement about file geometry is not
agreement about content.

**A claim withdrawn.** Earlier notes in this session called Cluster and Duotone
"the same composition from one session." The measurement does not support it —
they differ by 17.3% on the only content axis in their group. That claim came
from looking at the images, not from a header, and it has been removed rather
than tuned into existence. `test_proximity_is_ordered_by_measured_distance`
now pins only the ordering, which is what was actually measured.

`resolve_inside` orders the workspace-boundary check **before** the existence
check. Reversed, a refusal would answer "does this outside path exist?" for any
caller — a refusal that leaks the answer is not a refusal. The ordering is now
commented at the site and asserted in
`test_measure_refuses_paths_outside_the_workspace`.

A second finding was a **bad test, not a bad guard**: `../../../../etc/hosts`
resolves back *inside* the workspace from this CWD and is correctly allowed.
Containment was working; the test was asserting the wrong thing. It now uses a
depth that genuinely clears the root.

---

## What closes this layer

The map is complete when every element has a measured signature and every
imbalance is named rather than smoothed. Five asymmetries stand above, each
pointing at a decision:

1. Is the CLI a first-class surface or legacy? (12 concepts have no CLI path)
2. Does `session` need a CLI path, or is 75/0/8 correct?
3. Wire `spatial.py`, or remove its surface references?
4. Fix `_MARKERS`, or standardize on the env override?
5. Converge the two `workspace_root()` definitions?

**None of these is fixed here.** Naming them is the deliverable; deciding them is
the operator's.

---

## The diagnostic artifact (`docs/signature-bench-diagnostic.html`)

A focused variant the classifier approved. Not the full L0 → L5 walk — that scope
bled past the previous build; this one stops at the asymmetries and the
verdict. Anything that needs the live catalogue is rendered by a script the
artifact cites rather than inlined as stale constants.

**Render wrapper.** `scripts/render_bench.py` reads each catalogue through
`xobpm.modality` + `xobpm.proximity` and writes `docs/bench-data.json`. The
artifact consumes the JSON so its range-console operates on measured-real
records, not on the captured fallback. Failures on individual files are
recorded as `unmeasured` entries and surfaced in the artifact footer —
rendering never fails because the catalogues are absent.

**Governance pre-flight.** The artifact's intent was classified by
`xobpm.governance.PatternClassifier.classify` before it was generated: verdict
`ALLOW_SAFE`, reversibility `DETERMINISTIC_INVERTIBLE`, source
`operator://console`, confidence 1.0, noise 0.695. The classifier output is
cited in the artifact's footer so the artifact carries the receipt for its
own existence.

**What this variant deliberately doesn't include** (held for the next pass):

- The full L0 → L5 stack pipe (L0 is vendor, not a deliverable).
- Inline PICS / TRACKS arrays — replaced by `docs/bench-data.json`.
- The skill rail and learning surface (L5) — separate build, separate artifact.

The next move is the L5 build (the learning surface, `app/`); this variant
closes out the L4 layer cleanly first.
