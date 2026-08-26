"""Unit tests for xobpm embedded automation & DSP pedals."""

from __future__ import annotations

import json
from pathlib import Path

from xobpm import (
    AutomationController,
    Rack,
    build_automation_rack,
    build_massano_transition_board,
    build_spatial_expansion_board,
    build_strobe_isolation_board,
    build_sunrise_washout_board,
    fx,
    load_rig,
    make_crossover_pedal,
    make_filter_pedal,
    make_spatial_pedal,
)
from xobpm.harvest import ADAPTERS, harvest_automation


def test_build_automation_rack():
    rack = build_automation_rack()
    assert isinstance(rack, Rack)
    expected_pedals = {
        "spatial",
        "crossover",
        "series_filter",
        "reverb_shimmer",
        "ping_pong_delay",
        "thermal_washout",
        "transient_compressor",
        "parallel_limiter",
    }
    assert set(rack.names()) == expected_pedals


def test_spatial_pedal_knobs_and_binding():
    pedal = make_spatial_pedal()
    assert pedal.name == "spatial"
    assert "radius" in pedal.knob_names
    assert "stereo_width" in pedal.knob_names
    assert pedal.knob("radius").lo == 10.0
    assert pedal.knob("radius").hi == 10000.0
    assert pedal.binding is not None
    assert pedal.binding.kind == "phrase"
    rendered = pedal.binding.render({"radius": 50.0, "sensitivity": 0.8, "stereo_width": 1.5})
    assert "radius=50.0m" in rendered
    assert "width=1.5x" in rendered


def test_crossover_pedal_sub_anchor():
    pedal = make_crossover_pedal()
    assert pedal.name == "crossover"
    assert pedal.knob("split_freq").default == 120.0
    assert pedal.knob("low_width").default == 1.0
    assert pedal.effective_mutates is False


def test_low_width_doc_discloses_inverted_polarity():
    # low_width's "x" unit means the OPPOSITE of its siblings: for
    # stereo_width/high_width, larger x = wider (1.0 = neutral). For
    # low_width, larger x = NARROWER (1.0 = "mono punch", its own maximum).
    # The doc must say so explicitly rather than leave a reader to infer it
    # from the SEMANTIC_RULES "tight"/"focus" values alone.
    pedal = make_crossover_pedal()
    doc = pedal.knob("low_width").doc.lower()
    assert "invert" in doc or "opposite" in doc, pedal.knob("low_width").doc


def test_filter_pedal_series_isolation():
    pedal = make_filter_pedal()
    assert pedal.name == "series_filter"
    assert pedal.knob("hpf_cutoff").default == 20.0
    assert pedal.knob("lpf_cutoff").default == 20000.0
    assert pedal.knob("resonance_q").default == 0.707


def test_automation_controller_thermal_washout():
    ctrl = fx()
    frames = ctrl.generate_thermal_washout_board(start_elevation=-2.5, end_elevation=0.0, steps=10)
    assert len(frames) == 10
    first_frame = frames[0]
    last_frame = frames[-1]
    assert first_frame["lpf_cutoff_hz"] == 20000.0
    assert first_frame["reverb_decay_s"] == 1.2
    assert last_frame["lpf_cutoff_hz"] == 800.0
    assert last_frame["reverb_decay_s"] >= 7.5


def test_automation_controller_sub_beat_transition():
    ctrl = AutomationController()
    frames = ctrl.generate_sub_beat_transition(total_bars=32, steps_per_bar=16)
    assert len(frames) == 512
    # Verify drop floor snapback at Bar 32 downbeat
    drop_frame = [f for f in frames if f.bar == 32.0 and f.beat == 1.0][0]
    assert drop_frame.reverb_wet == 0.06
    assert drop_frame.crossfader == 1.0
    assert drop_frame.annotation == "★ DROP DOWNBEAT: SNAP DRY"


def test_builder_and_toml_preset_definitions_agree():
    """Each preset board is defined twice — in automation.py and in
    boards/automation.toml — and the two must render to the same chain.

    They silently diverged before: the TOML used linear sweeps (``~``) where the
    builders used exponential (``^``), so two boards sharing a name produced
    different value sets. Separately, both builders defaulted to a uniform step
    count that resolved past DEFAULT_MAX_FRAMES, so calling them with no
    arguments raised while the TOML entries loaded fine. Neither showed up
    because no test compared the two sources.
    """
    from xobpm.chain import render_chain

    rig = load_rig(str(Path(__file__).parent.parent / "boards" / "automation.toml"))
    builders = {
        "sunrise-washout": build_sunrise_washout_board,
        "spatial-expansion": build_spatial_expansion_board,
        "massano-transition": build_massano_transition_board,
        "strobe-isolation": build_strobe_isolation_board,
    }
    for name, builder in builders.items():
        from_code = builder()
        from_toml = rig.get_board(name)
        assert render_chain(from_code.chain) == render_chain(from_toml.chain), (
            f"{name}: builder and TOML define different chains"
        )
        # Defaults must also resolve — a preset that raises on .frames() is not
        # a preset, and the builders are exported in __all__.
        assert len(from_code.frames()) == len(from_toml.frames())


def test_preset_board_builders():
    rack = build_automation_rack()

    # 1. Sunrise washout board: 2 swept axes (solar_elevation, lpf_cutoff) -> 8 * 8 = 64 frames
    b_sunrise = build_sunrise_washout_board(steps=8)
    frames_sunrise = b_sunrise.resolve(rack)
    assert len(frames_sunrise) == 64
    assert b_sunrise.mutating(rack) == []

    # 2. Spatial expansion board: 3 swept axes (radius, stereo_width, high_width) -> 4 * 4 * 4 = 64 frames
    b_spatial = build_spatial_expansion_board(steps=4)
    frames_spatial = b_spatial.resolve(rack)
    assert len(frames_spatial) == 64

    # 3. Massano transition board: 4 swept axes -> 3 * 3 * 3 * 3 = 81 frames
    b_massano = build_massano_transition_board(steps=3)
    frames_massano = b_massano.resolve(rack)
    assert len(frames_massano) == 81

    # 4. Strobe isolation board: 2 swept axes (hpf_cutoff, lpf_cutoff) -> 5 * 5 = 25 frames
    b_strobe = build_strobe_isolation_board(steps=5)
    frames_strobe = b_strobe.resolve(rack)
    assert len(frames_strobe) == 25


def test_controller_resolve_emit_and_run():
    ctrl = fx()
    board = build_sunrise_washout_board(steps=4)

    # Resolution: 4 * 4 = 16 frames
    frames = ctrl.resolve_board(board)
    assert len(frames) == 16

    # Plan emission
    plan_jsonl = ctrl.emit_plan(board)
    lines = [json.loads(line) for line in plan_jsonl.strip().split("\n")]
    assert len(lines) == 16
    assert lines[0]["board"] == "sunrise-washout"
    assert lines[0]["mutates"] is False
    assert len(lines[0]["actions"]) == 2

    # Execution (read-only frames execute cleanly)
    results = ctrl.run_board(board)
    assert len(results) == 16
    assert all(r.status == "executed" for r in results)


def test_harvest_automation_adapter():
    assert "automation" in ADAPTERS
    assert "dsp" in ADAPTERS
    harvested = harvest_automation()
    assert isinstance(harvested, Rack)
    assert len(harvested.pedals) == 8
    assert all(p.source == "automation" for p in harvested.pedals.values())


def test_automation_rig_toml_loading():
    rig_path = Path(__file__).parent.parent / "boards" / "automation.toml"
    assert rig_path.exists()
    rig = load_rig(rig_path)
    assert rig.name == "automation"
    expected_boards = {
        "sunrise-washout",
        "spatial-expansion",
        "massano-transition",
        "strobe-isolation",
    }
    assert set(rig.names()) == expected_boards
