"""xobpm.argv_semantic_index — Regex & Parallel Semantic Index for Class Argv Refinement.

Combines high-precision regex extraction with parallel semantic embedding indices
to iteratively refine, tokenize, and validate class argv parameters.
"""

from __future__ import annotations

import concurrent.futures
import re
from dataclasses import dataclass
from re import Pattern
from typing import Any, Final

# --------------------------------------------------------------------------
# Regex Parsing Grammar for Class Argvs
# --------------------------------------------------------------------------

# Matches: key=value, --flag=value, -f value, positional values, unit annotations
_ARGV_KV_REGEX: Final[Pattern[str]] = re.compile(
    r"""
    (?:--?[\w-]+|[A-Za-z_]\w*)          # Key or flag name
    (?:=(?:[^\s"']+|"[^"]*"|'[^']*'))   # Equals and value (quoted or unquoted)
    |(?:"[^"]*"|'[^']*'|[^\s"']+)       # Or raw positional argument
    """,
    re.VERBOSE,
)

# Extracts key, operator, value, and optional unit suffix (e.g. radius=25.0m, --cutoff=20000Hz)
_PARAM_SPLIT_REGEX: Final[Pattern[str]] = re.compile(
    r"""
    ^(?:--)?(?P<key>[A-Za-z_][\w-]*)     # Key identifier
    (?:(?P<op>[:=])(?P<raw_val>.*?))?$    # Optional operator & value
    """,
    re.VERBOSE,
)

# Strips known physical/musical units
_UNIT_SUFFIX_REGEX: Final[Pattern[str]] = re.compile(
    r"^(?P<num>[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)(?P<unit>dB|Hz|kHz|m|s|ms|deg|lux|x|Q|ratio|BPM)?$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedArgvToken:
    """One tokenized and parsed class argv component."""

    raw_token: str
    key: str
    value: Any
    unit: str
    is_positional: bool


@dataclass(frozen=True, slots=True)
class SemanticCandidate:
    """A semantic indexing candidate for a parameter name or class attribute."""

    canonical_name: str
    domain: str
    synonyms: tuple[str, ...]
    doc: str
    default_unit: str


# Domain Semantic Index Registry for Parameter Resolution
SEMANTIC_LEXICON: Final[tuple[SemanticCandidate, ...]] = (
    SemanticCandidate("radius", "spatial", ("distance", "range", "horizon", "spread"), "Spatial proximity radius", "m"),
    SemanticCandidate("stereo_width", "spatial", ("width", "pan", "field", "soundstage"), "Stereo diffusion width", "x"),
    SemanticCandidate("hpf_cutoff", "filter", ("hpf", "highpass", "lowcut", "bass_cut"), "High-pass filter cutoff", "Hz"),
    SemanticCandidate("lpf_cutoff", "filter", ("lpf", "lowpass", "highcut", "top_cut"), "Low-pass filter cutoff", "Hz"),
    SemanticCandidate("resonance_q", "filter", ("q", "resonance", "res", "sharpness"), "Filter resonance Q factor", "Q"),
    SemanticCandidate("wet_dry", "reverb_delay", ("wet", "dry", "mix", "blend"), "Wet/dry mix balance", "ratio"),
    SemanticCandidate("decay", "reverb", ("tail", "time", "decay_s", "reverb_time"), "Reverb decay tail time", "s"),
    SemanticCandidate("feedback", "delay", ("fb", "regeneration", "repeats", "echoes"), "Delay regenerative feedback", "ratio"),
    SemanticCandidate("thermal_radiance", "ephemeris", ("lux", "radiance", "sunlight", "brightness"), "Solar thermal lux radiance", "lux"),
    SemanticCandidate("solar_elevation", "ephemeris", ("elevation", "sun_angle", "altitude", "zenith"), "Sun elevation/depression angle", "deg"),
)


class ArgvSemanticIndexer:
    """Parallel semantic index and regex parser for refining class argvs."""

    def __init__(self, lexicon: tuple[SemanticCandidate, ...] = SEMANTIC_LEXICON) -> None:
        self.lexicon = lexicon
        self._lookup: dict[str, SemanticCandidate] = {}
        for cand in self.lexicon:
            self._lookup[cand.canonical_name.lower()] = cand
            for syn in cand.synonyms:
                self._lookup[syn.lower()] = cand

    def parse_argv_string(self, argv_str: str) -> list[str]:
        """Extracts individual argv tokens using strict regex grammar."""
        matches = _ARGV_KV_REGEX.findall(argv_str)
        return [m.strip().strip("\"'") for m in matches if m.strip()]

    def resolve_single_token(self, token: str) -> ParsedArgvToken:
        """Resolves a single token string into a typed, canonicalized parameter."""
        match = _PARAM_SPLIT_REGEX.match(token)
        if not match or not match.group("op"):
            # Positional argument
            val, unit = self._clean_numeric_unit(token)
            return ParsedArgvToken(raw_token=token, key="", value=val, unit=unit, is_positional=True)

        raw_key = match.group("key").lower()
        raw_val = match.group("raw_val").strip("\"'")

        # Semantic canonicalization
        cand = self._lookup.get(raw_key)
        canonical_key = cand.canonical_name if cand else raw_key
        val, unit = self._clean_numeric_unit(raw_val)
        if not unit and cand:
            unit = cand.default_unit

        return ParsedArgvToken(
            raw_token=token,
            key=canonical_key,
            value=val,
            unit=unit,
            is_positional=False,
        )

    def _clean_numeric_unit(self, raw_val: str) -> tuple[Any, str]:
        """Strips unit suffix and casts to float/int where applicable."""
        m = _UNIT_SUFFIX_REGEX.match(raw_val)
        if m:
            num_str = m.group("num")
            unit = m.group("unit") or ""
            val = float(num_str) if "." in num_str else int(num_str)
            return val, unit
        if raw_val.lower() in ("true", "1", "yes"):
            return True, ""
        if raw_val.lower() in ("false", "0", "no"):
            return False, ""
        return raw_val, ""

    def refine_argvs_parallel(self, argv_strings: list[str], max_workers: int = 4) -> list[dict[str, Any]]:
        """Refines multiple class argv strings in parallel across worker threads."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_idx = {
                executor.submit(self._refine_single_argv_line, s): i for i, s in enumerate(argv_strings)
            }
            results: list[dict[str, Any]] = [{}] * len(argv_strings)
            for future in concurrent.futures.as_completed(future_to_idx):
                idx = future_to_idx[future]
                results[idx] = future.result()
            return results

    def _refine_single_argv_line(self, line: str) -> dict[str, Any]:
        """Parses and refines a single line of class argvs."""
        tokens = self.parse_argv_string(line)
        parsed_tokens = [self.resolve_single_token(t) for t in tokens]

        named_kwargs: dict[str, Any] = {}
        positional_args: list[Any] = []

        for pt in parsed_tokens:
            if pt.is_positional:
                positional_args.append(pt.value)
            else:
                named_kwargs[pt.key] = pt.value

        return {
            "raw_line": line,
            "positional_args": positional_args,
            "named_kwargs": named_kwargs,
            "tokens": [
                {"key": t.key, "val": t.value, "unit": t.unit, "raw": t.raw_token} for t in parsed_tokens
            ],
        }
