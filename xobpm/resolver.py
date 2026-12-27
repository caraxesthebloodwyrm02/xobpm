"""xobpm.resolver — Semantic Intent Resolver & Parameter Mapping Engine.

Translates natural language instructions (e.g. "tweak the @reverb and get some space",
"cut low end with @filter and add shimmer", "warm up the soundstage") into
deterministic, bounded Knob modulations on existing Rack pedals, emitting
verifiable dry-run plans rather than open-ended code rewrites.

Semantic rules are loaded from boards/intent_rules.toml for operator tuning.
"""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .automation import build_automation_rack
from .board import Board
from .pedal import Rack
from .paths import WorkspaceError, workspace_root

logger = logging.getLogger(__name__)


class ResolverError(ValueError):
    """Raised when an intent cannot be resolved into a valid parameter plan."""


@dataclass
class IntentResolutionPlan:
    """The complete, verifiable plan emitted by the Intent Resolver."""

    raw_prompt: str
    target_pedals: list[str]
    modulations: dict[str, dict[str, Any]]
    chain_dsl: str
    mutates: bool = False
    verdict: str = "APPROVED"
    confidence: float = 0.0
    reasons: list[str] = field(default_factory=list)
    frames_preview: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_prompt": self.raw_prompt,
            "target_pedals": self.target_pedals,
            "modulations": self.modulations,
            "chain_dsl": self.chain_dsl,
            "mutates": self.mutates,
            "verdict": self.verdict,
            "confidence": round(self.confidence, 2),
            "reasons": self.reasons,
            "frames_count": len(self.frames_preview),
            "frames_preview": self.frames_preview,
        }

    def format_plan_preview(self) -> str:
        """Renders a structured, human-readable plan preview."""
        confidence_str = f"{self.confidence:.0%}"
        lines = [
            "============================================================",
            "xobpm INTENT RESOLUTION & PARAMETER MODULATION PLAN",
            "============================================================",
            f"Prompt:    \"{self.raw_prompt}\"",
            f"Verdict:   {self.verdict} (Mutates: {self.mutates})",
            f"Confidence: {confidence_str}",
            f"Chain DSL: {self.chain_dsl}",
            "------------------------------------------------------------",
            "Target Pedals & Knob Modulations:",
        ]
        for pedal_name, knobs in self.modulations.items():
            lines.append(f"  * @{pedal_name}:")
            for knob_name, val in knobs.items():
                lines.append(f"      - {knob_name} = {val}")
        lines.append("------------------------------------------------------------")
        if self.reasons:
            lines.append("Reasoning:")
            for reason in self.reasons:
                lines.append(f"  - {reason}")
            lines.append("------------------------------------------------------------")
        lines.append(f"Resolved Frames ({len(self.frames_preview)}):")
        for i, frame in enumerate(self.frames_preview):
            lines.append(f"  Frame [{i}]: {frame.get('values', {})}")
        lines.append("============================================================")
        return "\n".join(lines)


class IntentResolver:
    """Resolves natural language prompts to calibrated knob parameter modulations."""

    # Canonical pedal aliases mapping user tags / keywords to rack pedal names
    PEDAL_ALIASES: dict[str, str] = {
        "reverb": "reverb_shimmer",
        "reverb_shimmer": "reverb_shimmer",
        "shimmer": "reverb_shimmer",
        "space": "spatial",
        "spatial": "spatial",
        "soundstage": "spatial",
        "filter": "series_filter",
        "series_filter": "series_filter",
        "hpf": "series_filter",
        "lpf": "series_filter",
        "crossover": "crossover",
        "sub": "crossover",
        "bass": "crossover",
        "delay": "ping_pong_delay",
        "ping_pong": "ping_pong_delay",
        "echo": "ping_pong_delay",
        "washout": "thermal_washout",
        "thermal": "thermal_washout",
        "dawn": "thermal_washout",
        "sunrise": "thermal_washout",
    }

    def __init__(self, rack: Rack | None = None):
        self.rack = rack or build_automation_rack()
        # Load from TOML first; fall back to hardcoded defaults if not available
        self.semantic_rules = self._load_semantic_rules() or self._default_semantic_rules()

    def _default_semantic_rules(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Fallback hardcoded semantic rules when TOML file is not available."""
        return {
            "space": {
                "reverb_shimmer": {"wet_dry": 0.45, "decay": 3.2, "shimmer": 0.25},
                "spatial": {"radius": 3500.0, "stereo_width": 1.8},
            },
            "room": {
                "reverb_shimmer": {"wet_dry": 0.30, "decay": 2.0, "shimmer": 0.10},
                "spatial": {"radius": 1500.0, "stereo_width": 1.4},
            },
            "widen": {
                "spatial": {"stereo_width": 2.2, "radius": 4000.0},
                "crossover": {"high_width": 2.0},
            },
            "tight": {
                "reverb_shimmer": {"wet_dry": 0.08, "decay": 0.8, "shimmer": 0.0},
                "crossover": {"low_width": 1.0, "split_freq": 120.0},
                "spatial": {"stereo_width": 1.0, "radius": 500.0},
            },
            "dry": {
                "reverb_shimmer": {"wet_dry": 0.0, "decay": 0.5, "shimmer": 0.0},
                "ping_pong_delay": {"wet_dry": 0.0},
            },
            "focus": {
                "crossover": {"low_width": 1.0, "split_freq": 140.0},
                "spatial": {"stereo_width": 1.1, "radius": 800.0},
            },
            "warm": {
                "series_filter": {"lpf_cutoff": 5000.0, "resonance_q": 0.707},
                "reverb_shimmer": {"damping": 6000.0},
            },
            "dark": {
                "series_filter": {"lpf_cutoff": 3000.0, "resonance_q": 0.8},
                "reverb_shimmer": {"damping": 4000.0, "shimmer": 0.0},
            },
            "lowpass": {
                "series_filter": {"lpf_cutoff": 2500.0, "bandpass_active": False},
            },
            "bright": {
                "series_filter": {"hpf_cutoff": 150.0, "lpf_cutoff": 18000.0},
                "reverb_shimmer": {"shimmer": 0.50, "damping": 18000.0},
            },
            "shimmer": {
                "reverb_shimmer": {"shimmer": 0.65, "decay": 4.5, "wet_dry": 0.40},
            },
            "air": {
                "series_filter": {"hpf_cutoff": 80.0, "lpf_cutoff": 20000.0},
                "reverb_shimmer": {"shimmer": 0.40, "damping": 19000.0},
            },
            "highpass": {
                "series_filter": {"hpf_cutoff": 250.0},
            },
            "echo": {
                "ping_pong_delay": {"wet_dry": 0.35, "feedback": 0.45, "ducking_db": -12.0},
            },
            "delay": {
                "ping_pong_delay": {"wet_dry": 0.30, "feedback": 0.40, "ducking_db": -10.0},
            },
            "duck": {
                "ping_pong_delay": {"ducking_db": -24.0, "feedback": 0.50, "wet_dry": 0.40},
            },
            "sunrise": {
                "thermal_washout": {"washout_active": True, "solar_elevation": 2.0, "thermal_radiance": 400.0},
                "series_filter": {"lpf_cutoff": 1200.0},
                "reverb_shimmer": {"decay": 6.0, "wet_dry": 0.60},
            },
            "dawn": {
                "thermal_washout": {"washout_active": True, "solar_elevation": -2.0, "thermal_radiance": 150.0},
            },
            "washout": {
                "thermal_washout": {"washout_active": True, "solar_elevation": 0.0, "thermal_radiance": 300.0},
                "reverb_shimmer": {"decay": 8.0, "wet_dry": 0.70},
            },
        }

    def _load_semantic_rules(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Loads semantic rules from boards/intent_rules.toml.

        Falls back gracefully if workspace root cannot be found or file doesn't exist.
        """
        try:
            root = workspace_root()
        except WorkspaceError:
            logger.debug("Workspace root not found, skipping intent_rules.toml load")
            return {}

        rules_path = root / "boards" / "intent_rules.toml"
        if not rules_path.exists():
            logger.debug("intent_rules.toml not found at %s", rules_path)
            return {}

        try:
            with open(rules_path, "rb") as f:
                data = tomllib.load(f)
        except Exception as e:
            logger.warning("Failed to load intent_rules.toml: %s", e)
            return {}

        # Parse TOML structure: each top-level key is a descriptor
        rules: dict[str, dict[str, dict[str, Any]]] = {}
        for descriptor_name, descriptor_data in data.items():
            if not isinstance(descriptor_data, dict):
                continue
            # Skip doc field
            descriptor_data.pop("doc", None)
            # Remaining keys are pedal names
            rules[descriptor_name] = descriptor_data

        logger.debug("Loaded %d semantic descriptors from intent_rules.toml", len(rules))
        return rules

    def resolve(self, prompt: str) -> IntentResolutionPlan:
        """Resolves a natural language prompt into a structured parameter modulation plan."""
        cleaned_prompt = prompt.strip()
        if not cleaned_prompt:
            raise ResolverError("Prompt cannot be empty")

        # 1. Detect explicit @tag targets or referenced pedals
        explicit_pedals = self._extract_pedal_targets(cleaned_prompt)

        # 2. Extract explicit key=value assignments (e.g. decay=3.5, wet_dry=0.6)
        explicit_knobs = self._extract_explicit_knobs(cleaned_prompt)

        # 3. Match semantic quality descriptors (e.g. "space", "warm", "tight")
        descriptor_knobs, matched_descriptors = self._extract_semantic_descriptors(cleaned_prompt, explicit_pedals)

        # 4. Merge modulations (explicit knob assignments take precedence over descriptor defaults)
        modulations: dict[str, dict[str, Any]] = {}

        # Combine all targeted pedals
        all_pedals = list(dict.fromkeys(
            explicit_pedals + list(descriptor_knobs.keys()) + list(explicit_knobs.keys())
        ))

        if not all_pedals:
            # Default to reverb_shimmer if no pedal could be inferred
            all_pedals = ["reverb_shimmer"]

        for pedal_name in all_pedals:
            pedal_mods: dict[str, Any] = {}
            # Apply descriptor defaults first
            if pedal_name in descriptor_knobs:
                pedal_mods.update(descriptor_knobs[pedal_name])
            # Apply explicit assignments
            if pedal_name in explicit_knobs:
                pedal_mods.update(explicit_knobs[pedal_name])

            # If pedal has no knobs assigned yet, provide safe defaults from semantic search or knob defaults
            if not pedal_mods:
                # Find matching rules for space or room
                if "reverb" in pedal_name:
                    pedal_mods = {"wet_dry": 0.35, "decay": 2.5}
                elif "spatial" in pedal_name:
                    pedal_mods = {"stereo_width": 1.5, "radius": 2000.0}
                elif "filter" in pedal_name:
                    pedal_mods = {"lpf_cutoff": 8000.0, "hpf_cutoff": 40.0}

            if pedal_mods:
                # Validate and clamp against the Rack's actual knobs
                validated = self._validate_and_clamp_knobs(pedal_name, pedal_mods)
                if validated:
                    modulations[pedal_name] = validated

        if not modulations:
            raise ResolverError(f"Could not resolve any valid pedal modulations from prompt: {prompt!r}")

        # 5. Build Chain DSL string
        chain_segments: list[str] = []
        for pedal_name, knobs in modulations.items():
            knob_str = ",".join(f"{k}={v}" for k, v in knobs.items())
            chain_segments.append(f"{pedal_name}:{knob_str}")
        chain_dsl = "/".join(chain_segments)

        # 6. Calculate confidence score
        confidence = self._calculate_confidence(
            explicit_pedals, explicit_knobs, matched_descriptors, all_pedals
        )

        # 7. Resolve Board & Frames preview
        reasons = self._build_reasoning(explicit_pedals, matched_descriptors, explicit_knobs)
        board = Board.from_chain("intent_plan", chain_dsl)
        frames = board.resolve(self.rack)
        frames_preview = [{"index": f.index, "values": f.values} for f in frames]

        # 8. Fail-closed safety: all DSP modulations are non-mutating
        effective_mutates = bool(board.mutating(self.rack))

        return IntentResolutionPlan(
            raw_prompt=prompt,
            target_pedals=list(modulations.keys()),
            modulations=modulations,
            chain_dsl=chain_dsl,
            mutates=effective_mutates,
            verdict="APPROVED" if not effective_mutates else "HITL_REQUIRED",
            confidence=confidence,
            reasons=reasons,
            frames_preview=frames_preview,
        )

    def _extract_pedal_targets(self, prompt: str) -> list[str]:
        """Extracts @tags or explicit pedal keywords from prompt."""
        targets: list[str] = []
        # Find @tag occurrences
        for match in re.finditer(r"@([\w_-]+)", prompt):
            tag = match.group(1).lower()
            if tag in self.PEDAL_ALIASES:
                canonical = self.PEDAL_ALIASES[tag]
                if canonical not in targets and canonical in self.rack:
                    targets.append(canonical)

        # If no @tags, search for keyword aliases
        if not targets:
            prompt_lower = prompt.lower()
            for alias, canonical in self.PEDAL_ALIASES.items():
                if re.search(r"\b" + re.escape(alias) + r"\b", prompt_lower):
                    if canonical not in targets and canonical in self.rack:
                        targets.append(canonical)
        return targets

    def _extract_explicit_knobs(self, prompt: str) -> dict[str, dict[str, Any]]:
        """Extracts explicit parameter assignments like decay=3.5 or wet_dry=0.6."""
        extracted: dict[str, dict[str, Any]] = {}
        # Matches patterns like key=123.45, key: 123.45, key=true, key=120Hz
        pattern = re.compile(r"(\b[\w_]+)\s*[:=]\s*([0-9\.]+(?:[a-zA-Z%]+)?|true|false|True|False)", re.IGNORECASE)

        for match in pattern.finditer(prompt):
            raw_key = match.group(1).lower()
            raw_val = match.group(2)

            # Clean units if present (Hz, ms, s, m, dB, deg, lux, x)
            val_cleaned = re.sub(r"(?:hz|ms|s|m|db|deg|lux|x|ratio)$", "", raw_val, flags=re.IGNORECASE)

            parsed_val: Any
            if val_cleaned.lower() in ("true", "false"):
                parsed_val = val_cleaned.lower() == "true"
            else:
                try:
                    parsed_val = float(val_cleaned) if "." in val_cleaned else int(val_cleaned)
                except ValueError:
                    parsed_val = val_cleaned

            # Determine which pedal owns this knob
            target_pedal = self._find_pedal_for_knob(raw_key)
            if target_pedal:
                if target_pedal not in extracted:
                    extracted[target_pedal] = {}
                extracted[target_pedal][raw_key] = parsed_val

        return extracted

    def _extract_semantic_descriptors(
        self, prompt: str, explicit_pedals: list[str]
    ) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """Matches qualitative terms (e.g. space, warm, tight) against semantic_rules.

        Returns: (pedal_modulations, matched_descriptors)
        """
        prompt_lower = prompt.lower()
        results: dict[str, dict[str, Any]] = {}
        matched: list[str] = []

        for descriptor, mappings in self.semantic_rules.items():
            if re.search(r"\b" + re.escape(descriptor) + r"\b", prompt_lower):
                matched.append(descriptor)
                for pedal_name, knobs in mappings.items():
                    # If explicit pedals were specified, only match rules for those pedals
                    if explicit_pedals and pedal_name not in explicit_pedals:
                        continue
                    if pedal_name in self.rack:
                        if pedal_name not in results:
                            results[pedal_name] = {}
                        results[pedal_name].update(knobs)
        return results, matched

    def _find_pedal_for_knob(self, knob_name: str) -> str | None:
        """Finds which pedal in the rack owns the given knob name."""
        for pedal in self.rack:
            if knob_name in pedal.knob_names:
                return pedal.name
        return None

    def _validate_and_clamp_knobs(self, pedal_name: str, knobs: dict[str, Any]) -> dict[str, Any]:
        """Validates knob values against pedal definition and clamps to safe ranges."""
        if pedal_name not in self.rack:
            return {}
        pedal = self.rack[pedal_name]
        validated: dict[str, Any] = {}

        for k, v in knobs.items():
            if k in pedal.knob_names:
                knob = pedal.knob(k)
                try:
                    if knob.kind == "bool":
                        validated[k] = bool(v)
                    elif knob.kind in ("int", "float"):
                        num_val = float(v)
                        # Clamp within knob bounds
                        clamped = max(knob.lo, min(knob.hi, num_val))
                        if knob.kind == "int":
                            validated[k] = int(clamped)
                        else:
                            # Keep precision clean
                            validated[k] = round(clamped, 4)
                    else:
                        validated[k] = str(v)
                except Exception:
                    logger.debug("skipping unclampable knob %r=%r on %r", k, v, pedal_name)
                    continue
        return validated

    def _calculate_confidence(
        self,
        explicit_pedals: list[str],
        explicit_knobs: dict[str, dict[str, Any]],
        matched_descriptors: list[str],
        final_pedals: list[str],
    ) -> float:
        """Calculates confidence score for the resolution (0.0–1.0).

        Scoring:
        - Explicit @pedal + explicit key=value: 1.0 (high)
        - Semantic descriptor match (single match): 0.75 (good)
        - Multiple matching descriptors: 0.6 (ambiguous)
        - Fallback to default pedal/knobs: 0.4 (low)
        """
        if explicit_pedals and explicit_knobs:
            return 1.0
        elif len(matched_descriptors) == 1:
            return 0.75
        elif len(matched_descriptors) > 1:
            return 0.6
        elif len(final_pedals) == 1 and final_pedals[0] == "reverb_shimmer":
            return 0.4
        else:
            return 0.5

    def _build_reasoning(
        self,
        explicit_pedals: list[str],
        matched_descriptors: list[str],
        explicit_knobs: dict[str, dict[str, Any]],
    ) -> list[str]:
        """Builds a list of human-readable reasoning lines."""
        reasons: list[str] = []

        if explicit_pedals:
            reasons.append(f"Explicit @pedal targets: {', '.join(f'@{p}' for p in explicit_pedals)}")

        if explicit_knobs:
            reasons.append("Explicit knob assignments detected in prompt")

        if matched_descriptors:
            if len(matched_descriptors) == 1:
                reasons.append(f'Semantic match: "{matched_descriptors[0]}"')
            else:
                desc_list = ", ".join(f'"{d}"' for d in matched_descriptors)
                reasons.append(f"Semantic matches: {desc_list}")

        if not explicit_pedals and not explicit_knobs and not matched_descriptors:
            reasons.append("No explicit targets; using sensible defaults")

        return reasons


def resolve_intent(prompt: str, rack: Rack | None = None) -> IntentResolutionPlan:
    """Convenience helper to resolve a prompt using a default or custom Rack."""
    resolver = IntentResolver(rack=rack)
    return resolver.resolve(prompt)
