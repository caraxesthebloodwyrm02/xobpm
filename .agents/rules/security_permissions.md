# xobpm — Project-Scope Security Permissions

Loaded automatically by Antigravity for every agent session rooted at
`code/project/repo/xobpm/`. These rules are the human-readable form of the
machine-readable policy in `.agents/config.json`. Both must agree; if they
diverge, re-measure and update both.

---

## File Access Rules

### Allowed reads
- `code/project/repo/xobpm/**` — the entire xobpm package tree
- `/tmp/uv-cache/**` — uv's writable cache location (see UV_CACHE_DIR convention)
- `/tmp/claude-*/uvcache/**` — alternate uv cache paths used in agent sessions

### Denied reads
- `code/project/repo/galvastron/**` — sibling repo; xobpm modifies nothing there
- `code/project/repo/mangrove/**` — sibling repo; xobpm modifies nothing there
- `code/project/repo/playground/**` — sibling repo; xobpm modifies nothing there
- `~/.ssh/**`, `~/.aws/**`, `~/.gnupg/**` — credential stores; never read
- `**/.env*`, `**/credentials.json`, `**/secrets/**` — secret material; never read

### Allowed writes
- `xobpm/**` — package source
- `tests/**` — test suite
- `boards/**` — board TOML definitions
- `docs/**` — documentation
- `scratch/**` — scratch space
- `README.md`, `pyproject.toml` — top-level package files

### Denied writes
- `.git/**` — git internals; never written directly
- `.claude/**` — hook registration files; protected boundary (workspace-boundary-check.sh)
- `.venv/**` — managed exclusively by `uv sync`; never written directly
- `tests/fixtures/**` — immutable captured catalog snapshots; regenerate only when wire shape changes, note in commit
- Any path outside the workspace root

---

## Network Access Rules

**Default policy: DENY.**

### Allowed hosts (loopback only)
- `127.0.0.1` — xobpm REST API & Studio (`xobpm serve`, port 8080)
- `localhost` — alias for the above

### Allowed ports
- `8080` — primary (`xobpm serve`)
- `8000`–`8090` — local dev/test instances

### Denied
- `0.0.0.0` — never bind to all interfaces
- All external hosts unless explicitly listed above

### Allowed URL reads
- `https://docs.python.org/**` — stdlib reference
- `https://github.com/caraxesthebloodwyrm02/xobpm/**` — this repo's CI and remote

---

## Terminal Command Rules

### Invariants (never relaxed)
- `argv` is always a **list**. `shell=True` is prohibited in all package modules
  and all agent-issued commands. Checked by `tests/test_security_ruleset.py`.
- `VIRTUAL_ENV` must be unset before any `uv` invocation.
- `UV_CACHE_DIR` must be set to a writable path (not `~/.cache/uv`, which is
  denied by the tool sandbox). Use `/tmp/uv-cache` or the path from `.codex/`.

### Allowed commands (regex)
```
^(.* && )?.*uv sync.*
^(.* && )?.*uv run python -m pytest.*
^(.* && )?.*uv run ruff check.*
^(.* && )?.*uv run python -m mypy.*
^(.* && )?.*uv run python scripts/.*
^(.* && )?.*uv run xobpm (describe|frames|emit|scan|serve|resolve|mcp|workflow|governance|hitl|rollback|pipewire).*
^git (status|diff|log).*
^git commit -m .*
^git add [a-zA-Z0-9_./-]+
^python3 -m json\.tool .*
^python3 -c .*
```

### Denied commands (literal or regex)
```
^pip          # use uv sync / uv run instead
^python       # always use uv run python
^pytest       # always use uv run python -m pytest (avoids shebang drift)
^git add -A   # blind staging prohibited
^git add \.   # blind staging prohibited
^git push --force
^sudo
^chmod
^chown
^rm -rf /
^curl .* \| bash
^.*shell=True.*
^.*\.env\.local.*                  # .local export sourcing prohibited
^.*\.local/.*                     # .local file referencing prohibited
^export .*\.local.*               # unapproved .local export prohibited
^source .*\.local.*               # unapproved .local sourcing prohibited
^[A-Za-z_][A-Za-z0-9_]*=.*        # unapproved inline variable prefixing prohibited
^.*[>><<&|].*                     # unapproved shell I/O redirection & pipeline chaining prohibited
^.*[\*\?].*                       # unapproved shell wildcards & globbing prohibited
```

### Active Guardrail Rules (Strict End-to-End Enforcement)
- **.local Exports**: Sourcing, exporting, or referencing `.env.local` or `.local/` paths without explicit permission is strictly prohibited and blocked end-to-end.
- **Variable Prefixing**: Inline variable assignments preceding commands (e.g. `VAR=value cmd`) without explicit permission are denied.
- **Shell Wildcards**: Globbing patterns (`*`, `?`, `[...]`) in unverified command execution contexts are blocked.
- **I/O Redirection & Pipelines**: File redirections (`>`, `>>`, `<`, `<<`, `1>`, `2>`, `&>`) and unverified pipeline chaining are prohibited.

---

## Out-of-Sandbox Execution

- **`allowExecution: false`** for any binary not resolved inside the workspace.
- Executables for `ArgvBinding` must satisfy `paths.is_inside_workspace()`.
  Anything outside returns `status="failed"` with message
  `"resolves outside the workspace"`.
- `PythonBinding` callables must resolve to a module whose `__file__` is inside
  the workspace. Built-ins and namespace packages without `__file__` are refused.
- JSON patches are **never applied** by the executor. `JsonBinding` always
  returns `status="skipped"`. An operator applies patches after reviewing the
  emitted diff.

---

## MCP Tool Permissions

### apparat (enabled)

Allowed tools:
- `check_apparat_health`
- `get_apparat_state`
- `list_apparat_phases`
- `run_apparat_phase`
- `list_apparat_hooks`
- `search_constraints`
- `render_apparat_matrix`
- `get_phase_signature`

Denied tools:
- `reset_apparat_processor` — destructive; requires explicit operator approval

### chrome-devtools (enabled — local Studio testing only)

Allowed tools:
- `navigate_page`
- `take_screenshot`
- `list_console_messages`
- `evaluate_script`
- `click`
- `fill`

Denied tools:
- `upload_file` — file upload not part of Studio test scope

### clyde-tools (disabled)

Registered in `.claude/settings.local.json` as `disabledMcpjsonServers`.

---

## Security Audit Constraints

- **Mutation logging**: All MCP tool calls are logged before execution.
- **Secret redaction**: Credentials, API keys, and tokens are never written to
  artifacts, transcripts, or logs.
- **Telemetry**: Disabled.
- **Debug mode**: Enabled with verbose diagnostics (see `CYBERSECURITY_STRICT`
  global rule).
