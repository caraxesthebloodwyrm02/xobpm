"""xobpm.resolver — Semantic Intent Resolver & Parameter Mapping Engine.

Translates natural language instructions (e.g. "tweak the @reverb and get some space",
"cut low end with @filter and add shimmer", "warm up the soundstage") into
deterministic, bounded Knob modulations on existing Rack pedals, emitting
verifiable dry-run plans rather than open-ended code rewrites.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

# Intelligence layer imports
from .automation import build_automation_rack
from .bias import BalanceResult, balance_criterion, halt_bias, push_bias
from .board import Board
from .knob import KnobError, KnobRangeError
from .pedal import Rack
from .placement import make_placement_pedal
from .pos_engine import extract_intent, tokenize
from .synthesis import (
    Candidate,
    Stats,
    SynthesisWeights,
    extract_features,
    load_weights,
    rank_candidates,
    score,
)
from .timeout_gate import GateResult, TimeoutConfig, gate, load_timeout_config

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
    reasons: list[str] = field(default_factory=list)
    frames_preview: list[dict[str, Any]] = field(default_factory=list)
    # Intelligence layer output — empty list means synthesis was not run
    ranked_candidates: list[dict[str, Any]] = field(default_factory=list)
    synthesis_gate: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "raw_prompt": self.raw_prompt,
            "target_pedals": self.target_pedals,
            "modulations": self.modulations,
            "chain_dsl": self.chain_dsl,
            "mutates": self.mutates,
            "verdict": self.verdict,
            "reasons": self.reasons,
            "frames_count": len(self.frames_preview),
            "frames_preview": self.frames_preview,
        }
        if self.ranked_candidates:
            d["ranked_candidates"] = self.ranked_candidates
        if self.synthesis_gate:
            d["synthesis_gate"] = self.synthesis_gate
        return d

    def format_plan_preview(self) -> str:
        """Renders a structured, human-readable plan preview."""
        lines = [
            "============================================================",
            "xobpm INTENT RESOLUTION & PARAMETER MODULATION PLAN",
            "============================================================",
            f"Prompt:    \"{self.raw_prompt}\"",
            f"Verdict:   {self.verdict} (Mutates: {self.mutates})",
            f"Chain DSL: {self.chain_dsl}",
            "------------------------------------------------------------",
            "Target Pedals & Knob Modulations (synthesis-ranked):",
        ]
        for pedal_name, knobs in self.modulations.items():
            lines.append(f"  * @{pedal_name}:")
            for knob_name, val in knobs.items():
                lines.append(f"      - {knob_name} = {val}")
        if self.ranked_candidates:
            lines.append("------------------------------------------------------------")
            lines.append("Synthesis Ranking:")
            for c in self.ranked_candidates:
                bias_tag = c.get("bias_applied", "none")
                lines.append(
                    f"  [{c['rank']}] {c['pedal_name']}"
                    f"  score={c['biased_score']:.4f}"
                    f"  bias={bias_tag}"
                )
        if self.synthesis_gate:
            lines.append("------------------------------------------------------------")
            g = self.synthesis_gate
            lines.append(
                f"Gate: {g.get('elapsed_ms', 0):.1f}ms  "
                f"budget={g.get('budget_used_pct', 0):.0f}%  "
                f"fast_path={'yes' if g.get('fast_path_hit') else 'no'}"
            )
        lines.append("------------------------------------------------------------")
        lines.append(f"Resolved Frames ({len(self.frames_preview)}):")
        for i, frame in enumerate(self.frames_preview):
            lines.append(f"  Frame [{i}]: {frame.get('values', {})}")
        lines.append("============================================================")
        return "\n".join(lines)


def spearman_rank_correlation(ranks_a: dict[str, int], ranks_b: dict[str, int]) -> float:
    """Computes Spearman's rank correlation coefficient between two sets of ranks."""
    n = len(ranks_a)
    if n <= 1:
        return 1.0
    sum_d_sq = sum((ranks_a[item] - ranks_b.get(item, 0)) ** 2 for item in ranks_a)
    denom = n * (n**2 - 1)
    return round(1.0 - (6.0 * sum_d_sq / denom), 4)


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

    # Semantic descriptor rules mapping qualitative intent terms to knob modulations
    SEMANTIC_RULES: dict[str, dict[str, dict[str, Any]]] = {
        # Space / Ambience / Width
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
        # Tight / Dry / Punch / Focus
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
        # Warmth / Darkness / Lowpass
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
        # Brightness / Shimmer / Air / Highpass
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
        # Echo / Delay / Kinetic Ducking
        "echo": {
            "ping_pong_delay": {"wet_dry": 0.35, "feedback": 0.45, "ducking_db": -12.0},
        },
        "delay": {
            "ping_pong_delay": {"wet_dry": 0.30, "feedback": 0.40, "ducking_db": -10.0},
        },
        "duck": {
            "ping_pong_delay": {"ducking_db": -24.0, "feedback": 0.50, "wet_dry": 0.40},
        },
        # Thermal Washout / Dawn Transition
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

    def __init__(
        self,
        rack: Rack | None = None,
        *,
        weights: SynthesisWeights | None = None,
        timeout_config: TimeoutConfig | None = None,
        stats: Stats | None = None,
    ):
        self.rack = rack or build_automation_rack()
        self._weights = weights or load_weights()
        self._timeout_config = timeout_config or load_timeout_config()
        self._stats = stats or Stats()

    def resolve(self, prompt: str) -> IntentResolutionPlan:
        """Resolves a natural language prompt into a structured parameter modulation plan.

        Pipeline
        --------
        1. POS engine  — extract overall_direction and irreversible flags
        2. Alias / descriptor matching — build raw modulations dict
        3. Synthesis   — feature-vector score each matched pedal
        4. Bias        — push_bias (direction > 0) / halt_bias (direction < 0)
        5. Timeout gate — shed lowest-ranked if budget exceeded
        6. Re-order    — sort modulations by biased synthesis rank (best-first)
        7. Board + safety — chain DSL, frame preview, mutates check
        """
        cleaned_prompt = prompt.strip()
        if not cleaned_prompt:
            raise ResolverError("Prompt cannot be empty")

        # ── Step 1: POS intent extraction ───────────────────────────────────
        tokens = tokenize(cleaned_prompt)
        intent = extract_intent(tokens)
        overall_direction: int = intent["overall_direction"]   # +1 / -1 / 0
        has_irreversible: bool = intent["has_irreversible"]

        # ── Step 2: Alias / descriptor matching ─────────────────────────────
        explicit_pedals = self._extract_pedal_targets(cleaned_prompt)
        explicit_knobs = self._extract_explicit_knobs(cleaned_prompt)
        descriptor_knobs = self._extract_semantic_descriptors(cleaned_prompt, explicit_pedals)

        # Merge modulations (explicit knob assignments take precedence over descriptor defaults)
        modulations: dict[str, dict[str, Any]] = {}
        pedal_refused_reasons: list[str] = []
        pedal_clamp_reasons: list[str] = []
        all_pedals = list(dict.fromkeys(
            explicit_pedals + list(descriptor_knobs.keys()) + list(explicit_knobs.keys())
        ))
        if not all_pedals:
            all_pedals = ["reverb_shimmer"]

        for pedal_name in all_pedals:
            pedal_mods: dict[str, Any] = {}
            if pedal_name in descriptor_knobs:
                pedal_mods.update(descriptor_knobs[pedal_name])
            if pedal_name in explicit_knobs:
                pedal_mods.update(explicit_knobs[pedal_name])
            if not pedal_mods:
                if "reverb" in pedal_name:
                    pedal_mods = {"wet_dry": 0.35, "decay": 2.5}
                elif "spatial" in pedal_name:
                    pedal_mods = {"stereo_width": 1.5, "radius": 2000.0}
                elif "filter" in pedal_name:
                    pedal_mods = {"lpf_cutoff": 8000.0, "hpf_cutoff": 40.0}
            if pedal_mods:
                validated, refused, clamp_reports = self._validate_and_clamp_knobs(pedal_name, pedal_mods)
                pedal_refused_reasons.extend(refused)
                pedal_clamp_reasons.extend(clamp_reports)
                if validated:
                    modulations[pedal_name] = validated

        if not modulations:
            if pedal_refused_reasons:
                raise ResolverError(
                    "No pedal modulations survived validation from prompt "
                    f"{prompt!r}: " + "; ".join(pedal_refused_reasons)
                )
            raise ResolverError(f"Could not resolve any valid pedal modulations from prompt: {prompt!r}")

        # ── Step 3 + 4: Synthesis scoring + bias adjustment ─────────────────
        # Build one Candidate per resolved pedal, score it, apply direction bias.
        raw_candidates: list[Candidate] = []
        for pedal_name in modulations:
            pedal_obj = self.rack.get(pedal_name)
            if pedal_obj is None:
                continue
            feats = extract_features(pedal_obj, "intent_plan", self._stats)
            raw_score = score(feats, self._weights)
            raw_candidates.append(
                Candidate(
                    pedal_name=pedal_name,
                    board_name="intent_plan",
                    features=feats,
                    raw_score=raw_score,
                    rank=0,
                )
            )

        # Profile B weights: safety-first contrast
        weights_b = SynthesisWeights(
            safety=10.0,
            mutation_penalty=-5.0,
            history_success=1.0,
            history_failure=-1.0,
            popularity=0.5,
            user_priority=1.0,
            bias=0.0,
        )

        candidates_b = [
            Candidate(
                pedal_name=c.pedal_name,
                board_name="intent_plan",
                features=c.features,
                raw_score=score(c.features, weights_b),
                rank=0,
            )
            for c in raw_candidates
        ]

        ranked_a = rank_candidates(list(raw_candidates))
        ranked_b = rank_candidates(candidates_b)

        ranks_a = {c.pedal_name: c.rank for c in ranked_a}
        ranks_b = {c.pedal_name: c.rank for c in ranked_b}

        correlation = spearman_rank_correlation(ranks_a, ranks_b)

        # ── Step 5: Timeout gate wraps ranking + bias ─────────────────────
        ranked_with_bias: list[dict[str, Any]] = []

        def _rank_and_bias(cands: list[Candidate]) -> list[dict[str, Any]]:
            ranked = rank_candidates(list(cands))
            result: list[dict[str, Any]] = []
            for c in ranked:
                if overall_direction > 0:
                    biased = push_bias(c.raw_score)
                    bias_tag = "push"
                elif overall_direction < 0:
                    biased = halt_bias(c.raw_score)
                    bias_tag = "halt"
                else:
                    br: BalanceResult = balance_criterion(c.raw_score)
                    biased = br.adjusted
                    bias_tag = "balanced" if br.balanced else "unbalanced"
                result.append({
                    "pedal_name": c.pedal_name,
                    "rank": c.rank,
                    "raw_score": round(c.raw_score, 6),
                    "biased_score": round(biased, 6),
                    "bias_applied": bias_tag,
                    "features": {f.name: round(f.value, 4) for f in c.features},
                })
            return result

        gate_result: GateResult = gate(
            _rank_and_bias,
            raw_candidates,
            config=self._timeout_config,
        )
        ranked_with_bias = gate_result.result or []

        synthesis_gate = gate_result.to_dict()
        synthesis_gate["ab_comparison"] = {
            "profile_a_ranks": ranks_a,
            "profile_b_ranks": ranks_b,
            "rank_correlation": correlation,
        }

        # ── Step 6: Re-order modulations by biased synthesis rank ───────────
        pedal_rank: dict[str, int] = {
            entry["pedal_name"]: entry["rank"] for entry in ranked_with_bias
        }
        ordered_modulations: dict[str, dict[str, Any]] = dict(
            sorted(modulations.items(), key=lambda kv: pedal_rank.get(kv[0], 9999))
        )

        # ── Step 7: Build chain DSL, board, safety ──────────────────────────
        reasons: list[str] = [
            f"Mapped prompt to {len(ordered_modulations)} pedal(s) (synthesis-ranked).",
        ]
        if pedal_refused_reasons:
            reasons.extend(pedal_refused_reasons)
        if pedal_clamp_reasons:
            reasons.extend(pedal_clamp_reasons)
        if has_irreversible:
            reasons.append(
                f"Irreversible tokens detected: {intent['irreversible_tokens']}. HITL escalated."
            )
        if not gate_result.fast_path_hit:
            reasons.append(
                f"Gate: {gate_result.elapsed_ms:.1f}ms exceeded soft_ms; "
                f"shed {gate_result.shed_count} candidate(s)."
            )

        chain_segments: list[str] = []
        for pedal_name, knobs in ordered_modulations.items():
            knob_str = ",".join(f"{k}={v}" for k, v in knobs.items())
            chain_segments.append(f"{pedal_name}:{knob_str}")
        chain_dsl = "/".join(chain_segments)

        board = Board.from_chain("intent_plan", chain_dsl)
        frames = board.resolve(self.rack)
        frames_preview = [{"index": f.index, "values": f.values} for f in frames]
        effective_mutates = bool(board.mutating(self.rack)) or has_irreversible
        has_refused_knobs = bool(pedal_refused_reasons)

        return IntentResolutionPlan(
            raw_prompt=prompt,
            target_pedals=list(ordered_modulations.keys()),
            modulations=ordered_modulations,
            chain_dsl=chain_dsl,
            mutates=effective_mutates,
            verdict="HITL_REQUIRED" if (effective_mutates or has_irreversible or has_refused_knobs) else "APPROVED",
            reasons=reasons,
            frames_preview=frames_preview,
            ranked_candidates=ranked_with_bias,
            synthesis_gate=synthesis_gate,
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
        pattern = re.compile(
            r"(\b[\w_]+)\s*[:=]\s*(-?[0-9\.]+(?:[a-zA-Z%]+)?|true|false|True|False)", re.IGNORECASE
        )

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
    ) -> dict[str, dict[str, Any]]:
        """Matches qualitative terms (e.g. space, warm, tight) against SEMANTIC_RULES."""
        prompt_lower = prompt.lower()
        results: dict[str, dict[str, Any]] = {}

        for descriptor, mappings in self.SEMANTIC_RULES.items():
            if re.search(r"\b" + re.escape(descriptor) + r"\b", prompt_lower):
                for pedal_name, knobs in mappings.items():
                    # If explicit pedals were specified, only match rules for those pedals
                    if explicit_pedals and pedal_name not in explicit_pedals:
                        continue
                    if pedal_name in self.rack:
                        if pedal_name not in results:
                            results[pedal_name] = {}
                        results[pedal_name].update(knobs)
        return results

    def _find_pedal_for_knob(self, knob_name: str) -> str | None:
        """Finds which pedal in the rack owns the given knob name."""
        for pedal in self.rack:
            if knob_name in pedal.knob_names:
                return pedal.name
        return None

    def _validate_and_clamp_knobs(
        self, pedal_name: str, knobs: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        """Validate knob values against pedal definition, via ``Knob``'s own contract.

        Blend knobs (those in :data:`_BLEND_KNOBS`) **refuse** out-of-range values
        — 100 % wet means the signal stops referencing its own input, so the safe
        behaviour is to drop the modulation and surface HITL_REQUIRED with the
        knob named. Threshold knobs (Hz, ms, m, etc.) still clamp, since
        99 Hz is a normal low cut and 50000 m is still a radius — and they
        report the clamp so it stops being silent.

        Casting and range-checking go through :meth:`Knob.cast`, :meth:`Knob.coerce`
        and :meth:`Knob.clamp` rather than bare ``bool()``/``float()``/``max-min``.
        That is not cosmetic — the bare versions have three real, reachable bugs:

        * ``max(knob.lo, min(knob.hi, num_val))`` and a bare ``lo <= v <= hi``
          both raise ``TypeError`` when a bound is ``None`` (unbounded knobs
          carry no declared range by design — see harvested env/phase knobs in
          ``harvest/galvastron.py`` and ``harvest/mangrove.py``, reachable here
          via ``xobpm resolve --rack``). The old code caught that under a blanket
          ``except Exception`` and silently dropped the knob with no record at
          all — worse than a refusal. ``Knob.clamp``/``coerce`` already guard
          ``if self.lo is not None`` and pass an unbounded value through intact.
        * ``bool(v)`` is Python truthiness, not :meth:`Knob._cast_bool` — so the
          string ``"off"``, which is literally in the knob's own ``_FALSE`` set
          (``knob.py``), was being read as ``True``.
        * ``float(v)`` accepts a Python ``bool`` (``float(True) == 1.0``), which
          ``Knob._cast_number`` explicitly rejects so that ``gain:true`` cannot
          silently mean ``1.0``. The bare ``float()`` call bypassed that guard.

        Returns ``(validated, refused_reasons, clamp_reasons)``. Caller drops
        refused keys from its modulations dict and appends both reason lists to
        the plan.
        """
        if pedal_name not in self.rack:
            return {}, [], []
        pedal = self.rack[pedal_name]
        validated: dict[str, Any] = {}
        refused: list[str] = []
        clamp_reports: list[str] = []

        for k, v in knobs.items():
            if k not in pedal.knob_names:
                refused.append(f"knob {k}={v!r}: NOT APPLIED (no such knob on pedal {pedal_name!r})")
                continue
            knob = pedal.knob(k)

            try:
                cast_val = knob.cast(v)
            except KnobError as exc:
                refused.append(f"knob {k}={v!r}: NOT APPLIED ({exc})")
                continue

            if not knob.is_numeric:
                validated[k] = cast_val
                continue

            if (pedal_name, k) in _BLEND_KNOBS:
                try:
                    coerced = knob.coerce(cast_val)
                except KnobRangeError:
                    refused.append(
                        f"knob {k}={v} saturated at range "
                        f"[{knob.lo}, {knob.hi}]: NOT APPLIED (blend knob)"
                    )
                    continue
                validated[k] = round(coerced, 4) if knob.kind == "float" else coerced
                continue

            clamped = knob.clamp(cast_val)
            if clamped != cast_val:
                clamp_reports.append(
                    f"knob {k}={v} clamped to {clamped} (range [{knob.lo}, {knob.hi}])"
                )
            validated[k] = round(clamped, 4) if knob.kind == "float" else clamped

        return validated, refused, clamp_reports


def resolve_intent(prompt: str, rack: Rack | None = None) -> IntentResolutionPlan:
    """Convenience helper to resolve a prompt using a default or custom Rack."""
    resolver = IntentResolver(rack=rack)
    return resolver.resolve(prompt)


# Blend knobs — every ``unit == "ratio"`` knob on the shipped rack. They refuse
# saturation rather than clamp it: 100 % wet means the signal stops referencing
# its own input, so the safe behaviour is to drop the modulation and surface
# HITL_REQUIRED with the knob named. Threshold knobs (Hz, ms, m, etc.) still
# clamp, since 99 Hz is a normal low cut and 50000 m is still a radius.
#
# Computed at import from the union of the shared rack and the placement
# pedal so the constant covers both surfaces the resolver can see. The
# anti-drift test (``tests/test_resolver.py::test_blend_knob_set_matches_ratio_units``)
# enforces the same equivalence — a future ratio knob added without
# classifying it fails there.
#
# Keyed by (pedal name, knob name) rather than bare knob name, so a future
# knob-name collision across pedals — e.g. a harvested pedal reusing
# "wet_dry" for a non-ratio value — cannot misclassify either occurrence.
_BLEND_KNOBS: frozenset[tuple[str, str]] = frozenset(
    (pedal.name, knob.name)
    for pedal in (*build_automation_rack(), make_placement_pedal())
    for knob in pedal.knobs
    if knob.is_numeric and knob.unit == "ratio"
)
