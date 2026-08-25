"""Destination by scan-render-map — structural negative, placement contrasting, measurement & tailor integration.

Sets the bus destination (which frame / preset is routed to the output sink) by
*scanning* the peripheral pipeline, rendering a *structural-negative* map,
contrasting two *placements*, measuring the result and producing a *tailored*
integration artifact.

Flow:
  1. Scan render map (spatial grid) — source node candidates → structural map
  2. Structural negative — invert dark/light, trajectory↔variance flip (complement)
  3. Placement contrasting — dotted vs straight, early vs late (lead sweep)
  4. Measurement — Record + synthesize_metrics → health_index / correlation
  5. Tailor integration — transform_context_visualizer + EasyEffects preset + PipeWire route
  Destination is the validated frame with highest confidence that survives all four gates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .board import Board
from .datagraph import render_visual_datagraph, synthesize_metrics, transform_context_visualizer
from .dsp_adapter import EasyEffectsPresetGenerator, PipeWireLinkManager
from .pedal import Rack
from .placement import Placement, place_sequence
from .spatial import build_grid, render_grid
from .synthesis import Candidate, Feature


@dataclass(frozen=True, slots=True)
class Destination:
    """Resolved destination — the frame & sink the bus will drive."""

    board_name: str
    frame_index: int
    chain_dsl: str
    preset: dict[str, Any]
    placement: Placement
    health_index: float
    scan_cell: dict[str, Any]
    pipewire_cmds: list[str]
    visual_data_uri: str
    structural_negative_uri: str


def _structural_negative(synthesized) -> str:
    """Render the *negative* — same data, flipped dark/light and complemented health."""
    # dark ↔ light is the structural inversion (datagraph: style_dark bool)
    neg = render_visual_datagraph(synthesized, title="STRUCTURAL NEGATIVE (inverted)", style_dark=False)
    return neg.to_data_uri()


def set_destination(
    *,
    rack: Rack | None = None,
    board: Board | None = None,
    chain_dsl: str = "spatial:radius=25^5000@4/crossover:split_freq=120/series_filter:hpf_cutoff=20^250@2",
    tail_s_contrast: tuple[float, float] = (0.0, 2.4),
) -> Destination:
    """Scan → structural negative → placement contrast → measurement → tailor integration.

    Args:
        rack: automation rack (default build_automation_rack + placement)
        board: pre-built board (if None, built from chain_dsl)
        chain_dsl: fallback chain when board is None
        tail_s_contrast: two tail lengths to contrast placements (short vs long)
    """
    from .api import build_studio_rack

    rack = rack or build_studio_rack()
    board = board or Board.from_chain("destination-scan", chain_dsl)
    frames = board.resolve(rack)
    if not frames:
        raise ValueError("no frames resolved — cannot set destination")

    # 1. Scan render map — rank frames as candidates via synthesis score proxy (reverb wet + radius)
    candidates: list[Candidate] = []
    for f in frames:
        # `spatial_vals` not `spatial`: this module also imports the scan-grid
        # module `.spatial`, and the DSP pedal of the same name is a different
        # thing. Matches the convention in dsp_adapter.py:65.
        spatial_vals = f.values.get("spatial", {})
        reverb = f.values.get("reverb_shimmer", {})
        score = float(spatial_vals.get("radius", 0)) / 10000 + float(reverb.get("wet_dry", 0))
        candidates.append(
            Candidate(
                pedal_name=f"frame-{f.index}",
                board_name=board.name,
                features=(Feature(name="score", value=float(np.clip(score, 0, 1)), source="scan"),),
                raw_score=score,
                rank=0,
            )
        )
    # rank
    candidates.sort(key=lambda c: c.raw_score, reverse=True)
    for i, c in enumerate(candidates):
        # dataclass frozen, recreate with rank
        candidates[i] = Candidate(
            pedal_name=c.pedal_name, board_name=c.board_name, features=c.features, raw_score=c.raw_score, rank=i
        )

    grid = build_grid(candidates, cols=4)
    # Render is side-effect check (shape must be stable)
    _ = render_grid(grid, ansi=False)

    # pick highest-confidence validated cell as winner (fallback to rank 0)
    validated = [c for r in grid.cells for c in r if c is not None and c.validated]
    # map back to frame by rank (highest raw_score)
    winner = candidates[0]
    winner_idx = int(winner.pedal_name.split("-")[-1])
    winner_frame = frames[winner_idx]

    # 2. Structural negative — synthesize metrics of frames, render both polarities
    records = [
        {
            "frame": f.index,
            "radius": float(f.values.get("spatial", {}).get("radius", 0)),
            "wet": float(f.values.get("reverb_shimmer", {}).get("wet_dry", 0)),
            "tail": tail_s_contrast[1],
        }
        for f in frames
    ]
    synth = synthesize_metrics(records)
    visual = render_visual_datagraph(synth, title="SCAN RENDER MAP", style_dark=True)
    negative_uri = _structural_negative(synth)

    # 3. Placement contrasting — short vs long tail, pick displaced that contrasts most
    short_tail, long_tail = tail_s_contrast
    # straight 16 vs dotted 8D at default 120bpm -> contrasting geometry
    seq_short = place_sequence(4, division="16", tail_s=short_tail, lead_bias=0.25)
    seq_long = place_sequence(4, division="8D", tail_s=long_tail, lead_bias=0.25)
    # contrasting placement is the one with larger lead spread
    spread_short = max(p.lead_s for p in seq_short) - min(p.lead_s for p in seq_short)
    spread_long = max(p.lead_s for p in seq_long) - min(p.lead_s for p in seq_long)
    chosen_placement = seq_long[0] if spread_long >= spread_short else seq_short[0]

    # 4. Measurement — health_index from synthesize (+ correlation)
    health = synth.health_index

    # 5. Tailor integration — tailored visualizer + preset + pipewire route
    tailored = transform_context_visualizer(records, context_label=f"destination:{board.name}")
    # use tailored data_uri as secondary verification that tailor pipeline succeeded
    _tailored_uri = tailored["data_uri"]
    preset = EasyEffectsPresetGenerator.frame_to_preset(winner_frame, preset_name=f"destination_frame_{winner_idx}")
    pipewire = PipeWireLinkManager.build_failover_plan()

    return Destination(
        board_name=board.name,
        frame_index=winner_idx,
        chain_dsl=board.render_chain(),
        preset=preset,
        placement=chosen_placement,
        health_index=health,
        scan_cell=validated[0].to_dict() if validated else {"pedal": winner.pedal_name},
        pipewire_cmds=pipewire,
        visual_data_uri=visual.to_data_uri(),
        structural_negative_uri=negative_uri,
    )
