# xobpm

A pedalboard for the parameters scattered across a large codebase.

Typed knobs, chained into boards, expanded into batches, emitted into the
configuration idioms your code already has.

## The problem

Parameters live everywhere and nowhere. In this workspace, measured:

- Adding one **galvastron** command means editing **six** places — the dispatch
  switch, `displayRequestPath`, `printUsage`, `pkg/control.Build`, the
  `data-policy.json` allowlist, and both maps in `pkg/loop`. Miss the
  `pkg/control` entry and `isMutatingCommand` returns `false`, so a mutating
  command silently bypasses the `TRON_AFFIRMATION` gate.
- Adding one **mangrove** phase means editing **four** files, plus two
  hardcoded `13`s in the tests.
- Four unreconciled configuration idioms coexist: an env-bool
  (`MANGROVE_APPARAT_DEBUG`), a layered config with precedence
  (`golding/config.py`), a JSON policy plus a pure gate (`pkg/policy` +
  `pkg/gate`), and a comma-separated skip list plus a numeric threshold
  (`tron-health`).

xobpm is **not a fifth idiom.** It gathers those parameters into one surface and
compiles back down into the four that exist.

## The model

| | |
|---|---|
| **Knob** | one typed, ranged, named parameter |
| **Pedal** | a named unit of knobs wired to something real |
| **Rack** | the pedals available to you, usually harvested |
| **Board** | an ordered chain of pedals |
| **Rig** | a named set of boards — the batch unit |
| **Frame** | one fully-resolved parameter set |

A board with no sweeps resolves to one frame. A board with sweeps resolves to
the product across every swept axis. That expansion is the point: one short
line becomes a batch.

## Quick start

```bash
unset VIRTUAL_ENV && uv sync --group dev
uv run xobpm scan                 # harvest every catalog into ./rack.json
uv run xobpm describe eq          # see a pedal's knobs
```

Sweep tron-health's EQ master across its range and run the probes at each step:

```bash
uv run xobpm run --chain 'eq:master=0~127@5/tron_health'
```

That single line resolves to five frames, sets six environment variables per
frame, and runs the binary five times. The EQ's own gate —
`band * master / 127 >= threshold` — decides which probes fire at each level:

```
frame-0-master0     ran 0 probe(s)
frame-1-master31    ran 0 probe(s)
frame-2-master63    ran 0 probe(s)
frame-3-master95    ran 6 probe(s): registry, identity, engine, physics_constants, drift, sites
frame-4-master127   ran 6 probe(s): registry, identity, engine, physics_constants, drift, sites
```

## The chain DSL

Deliberately the same shape as mangrove's phase pipeline syntax, so anyone who
can read one can read the other.

```
scale:1.5                   scalar
clamp:0.0,5.0               two positional knobs, mapped by knob order
scale:factor=1.5            named knob
scale:0.5~2.0@4             4-point linear sweep
filter:0.1|0.5|0.9          explicit set, in written order
gain:sin(0.3,0.8)@16        waveform over one period (also tri, saw)

eq:master=64/scale:1.5/tron_health      a chain of three
```

Pedals are independent — each contributes its own namespaced block and does not
see what earlier pedals set. A board's meaning never depends on evaluation
order.

## Emit targets

```bash
uv run xobpm emit --target env    --chain 'eq:master=0~127@5'
uv run xobpm emit --target argv   --chain 'galvastron_list'
uv run xobpm emit --target phrase --chain 'initiate/scale:0.5~2.0@4/complete'
uv run xobpm emit --target json   --rig boards/policy.toml
uv run xobpm emit --target plan   --rig boards/health.toml     # default
```

`phrase` renders the target's **own** syntax. For mangrove pedals that is its
pipeline form, which its dispatcher accepts directly:

```
initiate/scale:0.5/clamp:0.0,5.0/complete
initiate/scale:1.0/clamp:0.0,5.0/complete
initiate/scale:1.5/clamp:0.0,5.0/complete
initiate/scale:2.0/clamp:0.0,5.0/complete
```

`plan` is JSONL, one object per frame, carrying the resolved values, the swept
axes, and the mutation verdict per action. It is the machine-readable batch
manifest.

## Execute for reads, emit for writes

xobpm invokes a frame only when **every** action in it is provably read-only. A
single mutating pedal defers the whole frame — never a partial execution, so a
deferred plan is one that has had no effect at all.

The verdict is not xobpm's opinion. `galvastron control-json` publishes an
explicit `mutation` boolean per command and xobpm inherits it. Everything else
**fails closed**: unknown means mutating.

Three further bounds:

- `argv` is always a list. Nothing is ever run with `shell=True`.
- The executable must resolve inside the workspace.
- `json` bindings are never executed. Applying a config patch is an operator
  action; xobpm only emits those.

## Harvesting

`xobpm scan` builds a rack from catalogs that already exist — you do not
re-describe your codebase.

| Catalog | Source | Yields |
|---|---|---|
| `galvastron` | `control-json` | 16 command pedals + 1 env pedal (8 knobs) |
| `mangrove` | `PHASE_REGISTRY` | 13 phase pedals, knobs typed by `signature`, ordered by `param_map` |
| `tron-health` | `eq.go` + `--list-probes` | the 3-band EQ, the probe runner |

Some measured facts encoded in the adapters:

- galvastron **exits 0 even when policy loading fails**, printing the error to
  stdout, so the exit code is never trusted — the payload is validated by its
  `schema_version`.
- `findDefaultPath` probes `./`, `../` and `../../` and never `config/`, so
  `GALVASTRON_DATA_POLICY` is always set explicitly.
- mangrove harvest runs that package's **own interpreter in a subprocess**,
  because `mangrove_platform/` on `sys.path` makes an in-process `import mcp`
  resolve to the local package rather than the installed distribution.
- Six mangrove phases are registered with `signature=None`, which bypasses
  parameter validation. They are harvested as zero-knob pedals — xobpm does not
  invent knobs the registry never declared.
- `compliance_baseline` writes LICENSE, NOTICE and TERMS_OF_ENGAGEMENT.md to
  disk. It is hard-marked mutating and can never be executed.
- tron-health EQ bands are assigned by **registration index**, not by name, and
  there are **six** probes, not the five the package docs claim. The sixth,
  `sites`, lands in `mid`.
- **automation / dsp** pedals (`spatial`, `crossover`, `series_filter`, `reverb_shimmer`, `ping_pong_delay`, `thermal_washout`) are built-in and auto-harvested. They power sub-beat parameter curves, frequency crossovers, and solar ephemeris sweeps.

## Automation & DSP Surface

`xobpm.automation` provides ready-to-use audio and telemetry pedals:

```python
from xobpm import fx, build_sunrise_washout_board

ctrl = fx()
board = build_sunrise_washout_board(steps=8)
plan = ctrl.emit_plan(board)
```

Pre-configured rigs live in `boards/automation.toml`:
* `sunrise-washout`: Autonomous LPF plunge ($20\text{kHz} \rightarrow 800\text{Hz}$) tied to dawn solar elevation.
* `spatial-expansion`: Stereo field expansion to $2.5\text{x}$ with $120\text{Hz}$ sub-anchor mono punch.
* `massano-transition`: 512-step sub-beat granular transition with Bar 32 downbeat snapback.
* `strobe-isolation`: Series HPF/LPF surgical bandpass ($250\text{Hz} - 3.5\text{kHz}$).

## Storage

Boards are TOML because a human writes them. Racks are JSON because `scan`
generates them and nobody hand-edits one.

```toml
rig = "health"

[[board]]
name = "master-sweep"
chain = "eq:master=0~127@8/tron_health"
doc = "Walk the master gain and run every gated probe at each step."
```

## Exit codes

`0` ok · `1` internal failure · `2` bad input · `3` every frame deferred

## Caps

Expansion is capped (default 256 frames). Passing the cap **refuses with the
real count and the contributing axes** rather than silently truncating — a plan
that quietly covers less than it claims is worse than one that will not build.

```
board 'sweep' resolves to 1600 frames, over max_frames=100
(eq.master=40, eq.threshold=40). Narrow a sweep or raise --max-frames
deliberately; xobpm will not silently truncate a batch.
```

## Development

```bash
unset VIRTUAL_ENV && uv sync --group dev
unset VIRTUAL_ENV && uv run python -m pytest -q     # NOT `uv run pytest`
unset VIRTUAL_ENV && uv run ruff check .
```

Zero runtime dependencies. Stdlib only.

## Cloud delivery

GitHub Actions verifies pull requests and produces distributable artifacts.
Pushing a `v*` tag creates a verified GitHub Release. See
[the cloud delivery loop](docs/CLOUD_DELIVERY.md) for the one-time remote setup,
branch-protection recommendation, daily synchronization flow, and release steps.
