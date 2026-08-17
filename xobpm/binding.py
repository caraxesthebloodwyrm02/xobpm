"""Bindings: what a pedal actually drives.

A pedal is inert on its own — a binding is the wire from its knobs to a real
knob somewhere in the workspace. Four kinds cover every parameter surface found
in this tree:

``env``     an environment variable block (tron-health's EQ, MANGROVE_APPARAT_DEBUG,
            the TRON_* gate vars)
``argv``    a command line (galvastron / bonnie subcommands)
``json``    a patch against a JSON config (data-policy.json)
``python``  a dotted callable (mangrove phase handlers)

xobpm deliberately does not invent a fifth configuration idiom. It compiles down
into the four that already exist.

Every binding exposes ``default_mutates``, the conservative answer to "does firing
this change anything?" It is ``True`` wherever the answer is not provably no —
see :mod:`xobpm.pedal` for how that default is overridden by a real catalog.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final

_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class BindingError(ValueError):
    """A binding could not be built or rendered."""


def _substitute(template: str, values: dict[str, Any], where: str) -> str:
    """Replace ``{knob}`` placeholders in ``template`` from ``values``.

    Deliberately not ``str.format``: a stray brace in a real command line should
    not raise a confusing KeyError, and no format-spec should ever be honoured
    from a stored board.
    """
    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            missing.append(name)
            return match.group(0)
        return str(values[name])

    out = _PLACEHOLDER.sub(repl, template)
    if missing:
        raise BindingError(f"{where}: no value for placeholder(s) {sorted(set(missing))}")
    return out


@dataclass(frozen=True, slots=True)
class EnvBinding:
    """Maps knob names to environment variable names.

    Rendering yields a plain ``{VAR: value}`` mapping. Setting an environment
    variable is not itself an action, so this binding never mutates.
    """

    keys: dict[str, str] = field(default_factory=dict)
    kind: str = "env"

    @property
    def default_mutates(self) -> bool:
        return False

    def render(self, values: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for knob_name, env_name in self.keys.items():
            if knob_name not in values:
                continue
            value = values[knob_name]
            out[env_name] = "1" if value is True else "0" if value is False else str(value)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "env", "keys": dict(self.keys)}


@dataclass(frozen=True, slots=True)
class ArgvBinding:
    """A command line, with ``{knob}`` placeholders in any element.

    ``argv`` is always a list. xobpm never builds a shell string and never runs
    anything with ``shell=True``.
    """

    argv: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    kind: str = "argv"
    cwd: str | None = None
    mutates: bool | None = None

    @property
    def default_mutates(self) -> bool:
        # Unknown commands are assumed to mutate. A harvest that knows better
        # (galvastron's control-json carries an explicit Mutation flag) sets
        # `mutates` and overrides this.
        return True if self.mutates is None else self.mutates

    def render(self, values: dict[str, Any]) -> list[str]:
        return [_substitute(part, values, "argv") for part in self.argv]

    def render_env(self, values: dict[str, Any]) -> dict[str, str]:
        return {k: _substitute(v, values, f"argv env {k}") for k, v in self.env.items()}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "argv", "argv": list(self.argv)}
        if self.env:
            out["env"] = dict(self.env)
        if self.cwd:
            out["cwd"] = self.cwd
        if self.mutates is not None:
            out["mutates"] = self.mutates
        return out


@dataclass(frozen=True, slots=True)
class JsonBinding:
    """A patch against a JSON config file.

    Rendering produces a list of ``{op, path, value}`` entries in RFC-6902 shape.
    xobpm emits these; it never applies them. Applying a config patch is an
    operator action.
    """

    path: str = ""
    pointers: dict[str, str] = field(default_factory=dict)
    kind: str = "json"

    @property
    def default_mutates(self) -> bool:
        return True

    def render(self, values: dict[str, Any]) -> list[dict[str, Any]]:
        ops: list[dict[str, Any]] = []
        for knob_name, pointer in self.pointers.items():
            if knob_name not in values:
                continue
            ops.append({"op": "replace", "path": pointer, "value": values[knob_name]})
        return ops

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "json", "path": self.path, "pointers": dict(self.pointers)}


@dataclass(frozen=True, slots=True)
class PythonBinding:
    """A dotted callable, ``package.module:function``.

    Rendering produces a call descriptor rather than performing the call, so a
    plan stays inspectable before anything runs.
    """

    target: str = ""
    kind: str = "python"
    mutates: bool | None = None

    def __post_init__(self) -> None:
        if self.target and ":" not in self.target:
            raise BindingError(
                f"python binding target {self.target!r} must be 'module.path:callable'"
            )

    @property
    def default_mutates(self) -> bool:
        return True if self.mutates is None else self.mutates

    @property
    def module(self) -> str:
        return self.target.split(":", 1)[0]

    @property
    def attr(self) -> str:
        return self.target.split(":", 1)[1]

    def render(self, values: dict[str, Any]) -> dict[str, Any]:
        return {"target": self.target, "kwargs": dict(values)}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "python", "target": self.target}
        if self.mutates is not None:
            out["mutates"] = self.mutates
        return out


@dataclass(frozen=True, slots=True)
class PhraseBinding:
    """A templated string rendered from knob values.

    The point of a phrase is that the *consumer* already has a runner. mangrove's
    dispatcher accepts ``scale:1.5`` directly, so the most useful thing xobpm can
    hand it is that string with the knobs resolved — not a call it would have to
    reassemble.

    ``dialect`` tells a consumer how to read the result (``mangrove.phase``).
    Rendering a string has no effect, so a phrase never mutates.
    """

    template: str = ""
    dialect: str = ""
    kind: str = "phrase"

    @property
    def default_mutates(self) -> bool:
        return False

    def render(self, values: dict[str, Any]) -> str:
        return _substitute(self.template, values, f"phrase {self.dialect or 'text'}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "phrase", "template": self.template}
        if self.dialect:
            out["dialect"] = self.dialect
        return out


Binding = EnvBinding | ArgvBinding | JsonBinding | PythonBinding | PhraseBinding

_BINDING_TYPES: Final[dict[str, type]] = {
    "env": EnvBinding,
    "argv": ArgvBinding,
    "json": JsonBinding,
    "python": PythonBinding,
    "phrase": PhraseBinding,
}


def binding_from_dict(data: dict[str, Any]) -> Binding:
    """Rebuild a binding from its serialized form."""
    kind = data.get("kind")
    if kind not in _BINDING_TYPES:
        raise BindingError(f"unknown binding kind {kind!r} (want one of {sorted(_BINDING_TYPES)})")
    match kind:
        case "env":
            return EnvBinding(keys=dict(data.get("keys", {})))
        case "argv":
            return ArgvBinding(
                argv=tuple(data.get("argv", ())),
                env=dict(data.get("env", {})),
                cwd=data.get("cwd"),
                mutates=data.get("mutates"),
            )
        case "json":
            return JsonBinding(path=data.get("path", ""), pointers=dict(data.get("pointers", {})))
        case "phrase":
            return PhraseBinding(
                template=data.get("template", ""), dialect=data.get("dialect", "")
            )
        case _:
            return PythonBinding(target=data.get("target", ""), mutates=data.get("mutates"))
