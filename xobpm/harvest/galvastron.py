"""Harvest galvastron's control surface.

``galvastron control-json`` publishes exactly what xobpm needs:

* ``configuration[]`` — ``{name, scope, default, effect}`` per environment knob
* ``surfaces[].commands[]`` — ``{name, request_path, access, mutation, output}``

The ``mutation`` boolean is the authority for xobpm's execute/emit split. It is
the same flag ``isMutatingCommand`` consults to decide whether ``TRON_AFFIRMATION``
is required, so a pedal harvested here inherits the binary's own verdict rather
than a guess made here.

Three measured host facts are handled explicitly:

1. **The binary exits 0 even when policy loading fails**, printing the error to
   stdout. So the exit code is never trusted — the payload is validated by its
   ``schema_version`` instead.
2. **Both CLIs refuse to run without ``TRON_OPERATOR``** (exit 4), so harvest
   supplies one.
3. ``findDefaultPath`` probes only ``./``, ``../`` and ``../../`` — never
   ``config/``. ``GALVASTRON_DATA_POLICY`` is therefore set explicitly.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from ..binding import ArgvBinding, EnvBinding
from ..knob import Knob
from ..paths import galvastron_root, subprocess_env
from ..pedal import Pedal, Rack

CONTROL_SCHEMA = "galvastron.control.v1"

# Which binary serves each surface published by control-json.
SURFACE_BINARIES = {
    "galvastron": "bin/galvastron",
    "bonnie": "bin/tron-root",
}

DEFAULT_OPERATOR = "xobpm"
DEFAULT_POLICY = "config/data-policy.json"


def _harvest_error(message: str) -> RuntimeError:
    from . import HarvestError

    return HarvestError(message)


def read_control_json(
    root: Path | None = None,
    *,
    operator: str = DEFAULT_OPERATOR,
    policy: str = DEFAULT_POLICY,
    timeout: int = 30,
) -> dict[str, Any]:
    """Run ``galvastron control-json`` and return the validated payload."""
    root = root or galvastron_root()
    binary = root / "bin" / "galvastron"
    if not binary.exists():
        raise _harvest_error(
            f"{binary} not built. Run `make build` in {root} first."
        )

    env = subprocess_env(extra={
        "TRON_OPERATOR": operator,
        "GALVASTRON_DATA_POLICY": policy,
    })

    try:
        completed = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            [str(binary), "control-json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=root,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _harvest_error(f"could not run {binary}: {exc}") from exc

    # Deliberately not checking completed.returncode: this binary exits 0 even
    # when it fails to load its policy, printing the error to stdout. The payload
    # is the only trustworthy signal.
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        head = completed.stdout.strip().splitlines()[:3] or [completed.stderr.strip()[:200]]
        raise _harvest_error(
            f"control-json did not return JSON (exit {completed.returncode}). "
            f"First lines: {head}"
        ) from exc

    validate_payload(payload)
    return payload


def validate_payload(payload: Any) -> None:
    """Reject anything that is not a recognised control payload.

    Called on both paths — the live subprocess and a caller-supplied payload —
    so an injected fixture is held to the same standard as real output.
    """
    if not isinstance(payload, dict):
        raise _harvest_error(
            f"control payload is {type(payload).__name__}, want an object"
        )
    if payload.get("schema_version") != CONTROL_SCHEMA:
        raise _harvest_error(
            f"unexpected control payload: schema_version="
            f"{payload.get('schema_version')!r}, want {CONTROL_SCHEMA!r}"
        )


def pedals_from_configuration(payload: dict[str, Any]) -> Pedal | None:
    """Fold ``configuration[]`` into a single env pedal.

    One pedal with N knobs rather than N pedals: these are all variables read by
    the same pair of binaries, and an operator setting three of them at once
    wants one step, not three.
    """
    from . import infer_kind, slug

    entries = payload.get("configuration") or []
    if not entries:
        return None

    knobs: list[Knob] = []
    keys: dict[str, str] = {}
    for entry in entries:
        name = entry.get("name")
        if not name:
            continue
        knob_name = slug(name).lower()
        default = entry.get("default")
        knobs.append(
            Knob(
                name=knob_name,
                kind=infer_kind(default),
                default=default if default not in (None, "") else None,
                doc=entry.get("effect", ""),
                unit=entry.get("scope", ""),
            )
        )
        keys[knob_name] = name

    return Pedal(
        name="galvastron_env",
        knobs=tuple(knobs),
        binding=EnvBinding(keys=keys),
        doc="Environment knobs published by galvastron control-json",
        mutates=False,
        source="galvastron:control-json",
    )


def pedals_from_surfaces(payload: dict[str, Any], root: Path) -> list[Pedal]:
    """One pedal per published command."""
    pedals: list[Pedal] = []
    for surface in payload.get("surfaces") or []:
        surface_name = surface.get("name", "")
        binary = SURFACE_BINARIES.get(surface_name)
        if binary is None:
            # A surface xobpm has no binary for is skipped loudly rather than
            # guessed at; see scan's summary output.
            continue
        for command in surface.get("commands") or []:
            pedal = _command_pedal(surface_name, command, binary, root)
            if pedal is not None:
                pedals.append(pedal)
    return pedals


def _command_pedal(
    surface: str, command: dict[str, Any], binary: str, root: Path
) -> Pedal | None:
    from . import slug

    name = command.get("name")
    request_path = command.get("request_path")
    if not name or not request_path:
        return None

    mutation = bool(command.get("mutation", True))

    knobs = [
        Knob(
            name="operator",
            kind="str",
            default=DEFAULT_OPERATOR,
            doc="TRON_OPERATOR; both CLIs exit 4 without it",
        ),
        Knob(
            name="policy",
            kind="str",
            default=DEFAULT_POLICY,
            doc="GALVASTRON_DATA_POLICY; the loader never probes config/ on its own",
        ),
    ]
    env = {
        "TRON_OPERATOR": "{operator}",
        "GALVASTRON_DATA_POLICY": "{policy}",
    }
    if mutation:
        knobs.append(
            Knob(
                name="affirmation",
                kind="str",
                default="",
                doc="TRON_AFFIRMATION; required because this command mutates",
            )
        )
        env["TRON_AFFIRMATION"] = "{affirmation}"

    return Pedal(
        name=slug(request_path).lower(),
        knobs=tuple(knobs),
        binding=ArgvBinding(
            argv=(binary, *name.split()),
            env=env,
            cwd=str(root),
            mutates=mutation,
        ),
        doc=f"{surface} {name} [{command.get('access', '?')}, output={command.get('output', '?')}]",
        mutates=mutation,
        source="galvastron:control-json",
    )


def harvest_galvastron(
    root: Path | None = None,
    *,
    payload: dict[str, Any] | None = None,
    operator: str = DEFAULT_OPERATOR,
    policy: str = DEFAULT_POLICY,
) -> Rack:
    """Build a rack from galvastron's control surface.

    Args:
        root: Package root. Defaults to the workspace's galvastron.
        payload: Pre-read control-json, for tests that use a fixture instead of
            the live binary.
    """
    root = root or galvastron_root()
    if payload is None:
        payload = read_control_json(root, operator=operator, policy=policy)
    else:
        validate_payload(payload)

    rack = Rack()
    env_pedal = pedals_from_configuration(payload)
    if env_pedal is not None:
        rack.add(env_pedal)
    for pedal in pedals_from_surfaces(payload, root):
        rack.add(pedal)
    return rack
