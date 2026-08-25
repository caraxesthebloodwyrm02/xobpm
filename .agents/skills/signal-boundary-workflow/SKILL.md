# Signal Boundary Workflow — Extended Core + Proximity Radius

**Scope:** Add boundaries → extend core signal proximity radius → scal/render → update map → generate executables → repeat via MCP

## Pattern
1. **Boundaries:** `terminal_constraints.json` adds `core_boundary_m=500`, `peripheral_boundary_m=15000`, `boundary_safety_margin=0.85`; `xobpm/terminal.py` validates `0<core<peripheral`, `margin∈(0,1]`, `max_radius ≤ peripheral`; `xobpm/session.py` caps radius at 15km.
2. **Extended radius:** `automation.py:spatial radius hi 10k→15k`, `terminal max_radius_m 10k→15k`, boards chains `25^5000 → 25^8000` (kernel bus) / `25^10000` (scan), session `min(15000, 2500*(1+3*stress))`.
3. **Scal & Render:** `scan → frames → emit → spatial grid (scan_parallel 4 workers, 100ms budget) → render_grid ANSI/pipewire` + `boards/routed_bus.toml` kernel-peripheral-bus (2×2×2×2×2×2×1=128 frames, max_frames 4096 buffered)
4. **Update Map:** `boards/automation.toml` + `routed_bus.toml` versioned as rig; `rack.json` regenerated via `xobpm scan`
5. **Generate executables:** `make build` (galvastron) + `make build-health` (tron-health) + `uv sync --group dev` (mangrove venv)
6. **MCP Repeat:** `xobpm mcp` stdio transport exposes 6 tools / 6 resources / 3 prompts; install via `opencode mcp add` / `claude mcp add`

## Install
```bash
unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
uv run xobpm rise
uv run xobpm scan --out rack.json
uv run xobpm mcp  # stdio
# MCP client:
# opencode mcp add xobpm -- uv run xobpm mcp
```

## Verify
```bash
uv run python -c "from xobpm.terminal import load_terminal_constraints; c=load_terminal_constraints(); print(c.core_boundary_m, c.peripheral_boundary_m, c.max_radius_m)"
uv run python -c "from xobpm.mcp_server import XobpmMcpServer; s=XobpmMcpServer(); print(len(s.get_tool_definitions()), len(s.get_resource_definitions()))"
uv run xobpm frames --chain 'spatial:radius=25^8000@4/series_filter:lpf_cutoff=20000^800@4' --rack rack.json
```

## Guarantees
- Fail-closed: `is_inside_workspace` jail unchanged
- No `shell=True`, no bypass of `max_frames` (4096 bus capped)
- All bounds via `Knob.cast` (bool→numeric rejected)
