# Privacy posture

**xobpm collects nothing.**

This document is short because the honest version is short. It describes what
the package does *not* do, and cites the file that makes each statement true.
Every claim is checked by `xobpm/compliance.py` against `policy/policy.json`.

Measured 2026-08-24.

---

## No data is collected

There is no analytics client, no crash reporter, no usage counter, and no
identifier of any kind generated or stored. Telemetry is disabled in the project
permission configuration (`.agents/config.json:8`, `"telemetry": false`).

## Nothing leaves the machine

The package makes exactly one kind of outbound request, and it cannot leave the
host:

| Call site | Host | Purpose |
|---|---|---|
| `cli._query_daemon` (`xobpm/cli.py:572`) | `127.0.0.1:8080`, a literal in the URL | Ask a locally running daemon for governance state |

The API server binds loopback by default (`api.py:909`, `:921`, `:939`). Every
other `http://` string in the package is a print statement showing an operator
where their own server is listening — not a request.

**Stated precisely:** this is not "xobpm makes no network calls." It makes
loopback calls to a daemon the operator started. The property is that nothing it
sends can leave the host.

## What is read, and what bounds it

xobpm reads files the operator points it at, and shells out to three sibling
packages to harvest their catalogs. Two bounds apply:

- Anything the executor invokes must resolve inside the workspace
  (`paths.is_inside_workspace`, gated at `run.py:247` and `run.py:316`).
- Any path named on a measurement command line is refused if it resolves outside
  the workspace, and that check runs *before* the existence check so a refusal
  cannot reveal whether an outside file exists (`measure.resolve_inside`).

Harvest adapters read wire-format stdout from read-only commands. They do not
send anything to those packages beyond the arguments needed to ask a question.

## What is written

Only inside this package directory. `.agents/config.json` restricts writes to
`xobpm/`, `tests/`, `boards/`, `docs/`, `scratch/`, `README.md` and
`pyproject.toml`, and denies `.git/`, `.claude/`, `.venv/` and
`tests/fixtures/`.

A JSON configuration patch is **emitted, never applied** — applying one is an
operator action.

## Personal material

The measurement layer was developed against the operator's own photography and
music catalogues. Those files live outside the package and are **not** read at
runtime by any code path: the adapters take a path argument, and nothing in the
package holds a default pointing at them. The measured values that appear in
`tests/test_load_bearing.py` are transcribed numbers — dimensions, byte counts,
durations — not copies of the material.

## No third parties

There are no third-party services, processors, or SDKs. The single runtime
dependency is numpy (BSD 3-Clause), which is a numerical library and performs no
I/O on xobpm's behalf. See NOTICE.

## Scope of this document

xobpm is an operator tool, not a hosted service. There is no user account, no
server operated by anyone but the person running it, and therefore no data
subject other than that person. If the package ever grows a surface that
transmits off-host, this document must change in the same commit — and
`policy/policy.json` requirement `R-NET-01` is the check that will fail if it
does not.
