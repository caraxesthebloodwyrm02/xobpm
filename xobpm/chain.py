"""The chain DSL.

Deliberately the same shape as mangrove's phase pipeline syntax
(``mangrove_platform/apparat/phase_validation.py``): steps are ``name:arg,arg``
and a chain joins them with ``/``. An operator who can read one can read the
other, and the positional-to-named mapping works the same way — the pedal's knob
order plays the part mangrove's ``param_map`` plays.

The argument charset is widened over mangrove's to carry sweeps::

    scale:1.5                   scalar
    clamp:0.0,5.0               two positional knobs
    scale:factor=1.5            named knob
    scale:0.5~2.0@4             4-point linear sweep
    filter:0.1|0.5|0.9          explicit set
    gain:sin(0.3,0.8)@16        waveform over one period

    gate:64/scale:0.5~2.0@4/clamp:0.0,5.0        a chain of three

Splitting is paren-aware, so the comma inside ``sin(0.3,0.8)`` is not mistaken
for an argument separator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final

from .sweep import ExpSweep, LinearSweep, SetSweep, Sweep, SweepError, WaveSweep

# Points used by `lo~hi` when no `@n` is given.
DEFAULT_SWEEP_POINTS: Final[int] = 5

_ARG_CHARS: Final[str] = r"a-zA-Z0-9_,.\-+~^@|()="

STEP_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^([a-zA-Z0-9_]+)(?::([{_ARG_CHARS}]+))?$"
)
CHAIN_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^[{_ARG_CHARS}:]+(?:/[{_ARG_CHARS}:]+)*$"
)

_WAVE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^([a-zA-Z]+)\(\s*(-?[0-9.]+)\s*,\s*(-?[0-9.]+)\s*\)(?:@([0-9]+))?$"
)
_LINEAR_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(-?[0-9.]+)~(-?[0-9.]+)(?:@([0-9]+))?$"
)
_EXP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(-?[0-9.]+)\^(-?[0-9.]+)(?:@([0-9]+))?$"
)
_NAMED_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^(?:--?)?([a-zA-Z_][a-zA-Z0-9_]*)=([{_ARG_CHARS}]+)$"
)


class ChainError(ValueError):
    """A chain or step could not be parsed."""


@dataclass(frozen=True, slots=True)
class Step:
    """One pedal invocation: which pedal, and what its knobs are set to.

    Positional settings are mapped onto knob names by the pedal's declared knob
    order at resolve time; named settings bypass that and address a knob directly.
    """

    pedal: str
    positional: tuple[Any, ...] = ()
    named: dict[str, Any] = field(default_factory=dict)

    def render(self) -> str:
        parts = [_render_value(v) for v in self.positional]
        parts += [f"{k}={_render_value(v)}" for k, v in self.named.items()]
        return f"{self.pedal}:{','.join(parts)}" if parts else self.pedal

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"pedal": self.pedal}
        if self.positional:
            out["positional"] = [_value_to_dict(v) for v in self.positional]
        if self.named:
            out["named"] = {k: _value_to_dict(v) for k, v in self.named.items()}
        return out


def _render_value(value: Any) -> str:
    return value.render() if isinstance(value, Sweep) else str(value)


def _value_to_dict(value: Any) -> Any:
    return value.to_dict() if isinstance(value, Sweep) else value


def split_args(text: str) -> list[str]:
    """Split on commas at paren depth zero.

    ``"sin(0.3,0.8)@16,2.0"`` -> ``["sin(0.3,0.8)@16", "2.0"]``
    """
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ChainError(f"unbalanced ')' in {text!r}")
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if depth != 0:
        raise ChainError(f"unbalanced '(' in {text!r}")
    parts.append("".join(current))
    return parts


def parse_value(token: str) -> Any:
    """Parse one argument token into a scalar string or a :class:`Sweep`.

    Scalars are returned as strings; the knob they land on decides their type.
    That keeps the parser free of any knowledge about pedals.
    """
    token = token.strip()
    if not token:
        raise ChainError("empty argument")

    if "|" in token:
        items = [part.strip() for part in token.split("|")]
        if any(not item for item in items):
            raise ChainError(f"empty value in set sweep {token!r}")
        return SetSweep(items=tuple(items))

    wave = _WAVE_PATTERN.match(token)
    if wave:
        shape, lo, hi, n = wave.groups()
        try:
            return WaveSweep(
                shape=shape,
                lo=float(lo),
                hi=float(hi),
                n=int(n) if n else DEFAULT_SWEEP_POINTS,
            )
        except SweepError as exc:
            raise ChainError(f"{token!r}: {exc}") from exc

    linear = _LINEAR_PATTERN.match(token)
    if linear:
        lo, hi, n = linear.groups()
        try:
            return LinearSweep(
                lo=float(lo), hi=float(hi), n=int(n) if n else DEFAULT_SWEEP_POINTS
            )
        except SweepError as exc:
            raise ChainError(f"{token!r}: {exc}") from exc

    exp = _EXP_PATTERN.match(token)
    if exp:
        lo, hi, n = exp.groups()
        try:
            return ExpSweep(
                lo=float(lo), hi=float(hi), n=int(n) if n else DEFAULT_SWEEP_POINTS
            )
        except SweepError as exc:
            raise ChainError(f"{token!r}: {exc}") from exc

    if "(" in token or ")" in token:
        raise ChainError(f"malformed sweep {token!r} (want shape(lo,hi)@n)")
    if "~" in token or "^" in token:
        raise ChainError(f"malformed range {token!r} (want lo~hi or lo~hi@n)")
    if "@" in token:
        raise ChainError(f"stray '@' in {token!r} (only sweeps take @n)")

    return token


def parse_step(text: str) -> Step:
    """Parse ``name`` or ``name:arg,arg`` into a :class:`Step`."""
    text = text.strip()
    match = STEP_PATTERN.match(text)
    if not match:
        raise ChainError(
            f"malformed step {text!r} (want 'pedal' or 'pedal:arg,arg')"
        )

    pedal, args_text = match.groups()
    if not args_text:
        return Step(pedal=pedal)

    positional: list[Any] = []
    named: dict[str, Any] = {}
    for token in split_args(args_text):
        token = token.strip()
        if not token:
            raise ChainError(f"empty argument in step {text!r}")
        name_match = _NAMED_PATTERN.match(token)
        if name_match:
            key, raw = name_match.groups()
            key = key.lstrip("-")
            if key in named:
                raise ChainError(f"step {text!r}: knob {key!r} set twice")
            named[key] = parse_value(raw)
        else:
            if named:
                raise ChainError(
                    f"step {text!r}: positional argument {token!r} after a named one"
                )
            positional.append(parse_value(token))

    return Step(pedal=pedal, positional=tuple(positional), named=named)


def parse_chain(text: str) -> list[Step]:
    """Parse a full ``a:1/b:2,3/c`` chain into ordered steps."""
    text = text.strip()
    if not text:
        raise ChainError("empty chain")
    if not CHAIN_PATTERN.match(text):
        raise ChainError(
            f"malformed chain {text!r} (want steps joined by '/', e.g. 'gate:64/scale:1.5')"
        )
    return [parse_step(part) for part in text.split("/")]


def render_chain(steps: list[Step]) -> str:
    """Inverse of :func:`parse_chain`, for round-trip display."""
    return "/".join(step.render() for step in steps)


def expand_chain(rack: Any, steps: list[Step]) -> dict[str, dict[str, str]]:
    """Expand steps (typically a preset's, naming only the knobs it sweeps) into
    a full per-pedal, per-knob token map against ``rack`` — every knob named, the
    swept ones with their sweep token verbatim, everything else at its own
    default. This is the "consumer-equivalent chain" derivation studio.js's
    ``buildChainString()`` performs client-side; ``xobpm/api.py``'s
    ``/api/chain/expand`` and ``tests/test_preset_parity.py`` both need the same
    shape, so it lives here rather than duplicated in each.

    Only named arguments are supported (every shipped preset uses them
    exclusively) — a positional argument raises :class:`ChainError` rather than
    being guessed at, as does a step naming a pedal absent from ``rack``.
    """
    overrides: dict[str, dict[str, str]] = {}
    for step in steps:
        if step.pedal not in rack:
            raise ChainError(f"unknown pedal {step.pedal!r} in chain")
        if step.positional:
            raise ChainError(f"step {step.render()!r}: expand_chain only supports named arguments")
        pedal_overrides = overrides.setdefault(step.pedal, {})
        for knob_name, value in step.named.items():
            pedal_overrides[knob_name] = _render_value(value)

    tokens: dict[str, dict[str, str]] = {}
    for pedal in rack:
        pedal_tokens = {}
        for knob in pedal.knobs:
            if knob.name in overrides.get(pedal.name, {}):
                pedal_tokens[knob.name] = overrides[pedal.name][knob.name]
            elif knob.kind == "bool":
                pedal_tokens[knob.name] = "true" if knob.default else "false"
            else:
                pedal_tokens[knob.name] = str(knob.default)
        tokens[pedal.name] = pedal_tokens
    return tokens
