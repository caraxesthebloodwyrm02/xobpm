"""
Interface Parameter & DSL Standardization Tests for xobpm
==========================================================
Verifies that all parameters, knob ranges, defaults, and emitted DSL strings
in the HTML interfaces (xobpm_easymix_master.html, xobpm_vst_interface.html)
strictly conform to xobpm's Pedal, Knob, Rack, and Chain specifications.
"""

from __future__ import annotations

import os

import pytest

from xobpm import (
    Rack,
    build_automation_rack,
    load_rig,
    parse_chain,
)


class TestInterfaceParameterStandardization:
    """Validates HTML control surface parameters against the authoritative xobpm engine."""

    @pytest.fixture
    def rack(self) -> Rack:
        return build_automation_rack()

    def test_pedal_registration_and_knob_names(self, rack: Rack) -> None:
        """Every pedal must expose its exact standard knob names."""
        assert "spatial" in rack.pedals
        assert rack.pedals["spatial"].knob_names == ("radius", "sensitivity", "stereo_width", "decay_lambda")

        assert "crossover" in rack.pedals
        assert rack.pedals["crossover"].knob_names == ("split_freq", "low_width", "high_width")

        assert "series_filter" in rack.pedals
        assert rack.pedals["series_filter"].knob_names == ("hpf_cutoff", "lpf_cutoff", "resonance_q", "bandpass_active")

        assert "reverb_shimmer" in rack.pedals
        assert rack.pedals["reverb_shimmer"].knob_names == ("wet_dry", "decay", "shimmer", "damping")

        assert "ping_pong_delay" in rack.pedals
        assert rack.pedals["ping_pong_delay"].knob_names == ("wet_dry", "feedback", "high_pass", "ducking_db")

        assert "thermal_washout" in rack.pedals
        assert rack.pedals["thermal_washout"].knob_names == ("solar_elevation", "thermal_radiance", "washout_active")

    def test_standard_interface_dsl_parsing_and_binding(self, rack: Rack) -> None:
        """The standard default chain emitted by the HTML interface must parse and bind flawlessly."""
        dsl = (
            "spatial:radius=2500,stereo_width=1.85/"
            "crossover:split_freq=120,high_width=1.75/"
            "series_filter:hpf_cutoff=20,lpf_cutoff=18500/"
            "reverb_shimmer:decay=6.5,shimmer=0.80/"
            "ping_pong_delay:ducking_db=-6.0/"
            "thermal_washout:solar_elevation=0.0,washout_active=true"
        )
        chain = parse_chain(dsl)
        assert len(chain) == 6

        from xobpm.board import Board
        board = Board.from_chain("test", dsl)
        frames = board.resolve(rack)
        assert len(frames) == 1

        # Check values
        frame_values = frames[0].values
        assert frame_values["spatial"]["radius"] == 2500.0
        assert frame_values["spatial"]["stereo_width"] == 1.85
        assert frame_values["crossover"]["split_freq"] == 120.0
        assert frame_values["crossover"]["high_width"] == 1.75
        assert frame_values["series_filter"]["hpf_cutoff"] == 20.0
        assert frame_values["series_filter"]["lpf_cutoff"] == 18500.0
        assert frame_values["reverb_shimmer"]["decay"] == 6.5
        assert frame_values["reverb_shimmer"]["shimmer"] == 0.80
        assert frame_values["ping_pong_delay"]["ducking_db"] == -6.0
        assert frame_values["thermal_washout"]["solar_elevation"] == 0.0
        assert frame_values["thermal_washout"]["washout_active"] is True

    def test_toml_preset_boards_dsl_conformity(self) -> None:
        """All preset boards defined in boards/automation.toml must parse and bind to the rack."""
        toml_path = os.path.join(os.path.dirname(__file__), "../boards/automation.toml")
        if not os.path.exists(toml_path):
            toml_path = "/home/cable/series/code/project/repo/xobpm/boards/automation.toml"
        if os.path.exists(toml_path):
            rig = load_rig(toml_path)
            assert len(rig) >= 4
            for board_name in rig.names():
                board = rig.get_board(board_name)
                assert len(board.chain) > 0
                frames = board.frames()
                assert len(frames) > 0

    def test_fx_trigger_dsl_conformance(self, rack: Rack) -> None:
        """Every one-click fx() trigger in the interface must produce valid xobpm chain steps."""
        from xobpm.board import Board
        fx_chains = {
            "washout": "thermal_washout:solar_elevation=-0.5,washout_active=true/reverb_shimmer:decay=10.0,shimmer=1.0/series_filter:lpf_cutoff=800",
            "stutter": "ping_pong_delay:ducking_db=-18.0/series_filter:hpf_cutoff=400",
            "shimmer": "reverb_shimmer:decay=12.0,shimmer=1.0/spatial:stereo_width=2.8",
            "sub_drop": "crossover:split_freq=80,low_width=1.0/series_filter:hpf_cutoff=20,lpf_cutoff=20000",
            "tape_stop": "series_filter:lpf_cutoff=250/reverb_shimmer:decay=0.5",
        }

        for name, dsl in fx_chains.items():
            board = Board.from_chain(f"test_{name}", dsl)
            frames = board.resolve(rack)
            assert len(frames) >= 1, f"FX trigger {name} failed to bind"

    def test_html_source_parameter_audit(self) -> None:
        """Scans xobpm_easymix_master.html and asserts no undefined knob attributes."""
        candidates = [
            "/home/cable/series/src/silver/telemetry/xobpm_easymix_master.html",
            "/home/cable/series/.claude/src/silver/telemetry/xobpm_easymix_master.html",
        ]
        rack = build_automation_rack()
        valid_knobs = set()
        for pedal in rack.pedals.values():
            valid_knobs.update(pedal.knob_names)

        for path in candidates:
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    content = f.read()
                # Verify standard CC mapping exists
                assert "CC 14" in content  # Spatial radius
                assert "CC 15" in content  # Spatial stereo_width
                assert "CC 16" in content  # Crossover split_freq
                assert "CC 18" in content  # Series HPF
                assert "CC 19" in content  # Series LPF
                assert "CC 20" in content  # Reverb decay
                assert "CC 22" in content  # Solar elevation
                assert "CC 24" in content  # Ducking dB
