"""
Unit test suite for EasyEffects & PipeWire native DSP adapters
==============================================================
"""

import json

from xobpm import (
    Board,
    EasyEffectsPresetGenerator,
    PipeWireLinkManager,
    build_automation_rack,
    emit,
)


class TestEasyEffectsPresetGenerator:
    """Validates translation of xobpm frames into valid EasyEffects output presets."""

    def test_single_frame_preset_structure(self) -> None:
        rack = build_automation_rack()
        board = Board.from_chain("washout_test", "series_filter:lpf_cutoff=800/reverb_shimmer:decay=8.5,wet_dry=0.75")
        frames = board.resolve(rack)
        assert len(frames) == 1

        preset = EasyEffectsPresetGenerator.frame_to_preset(frames[0], preset_name="washout_drop")
        assert "output" in preset
        assert "plugins_order" in preset["output"]
        assert "filter#1" in preset["output"]
        assert "reverberation" in preset["output"]

        # Check DSP parameter values
        assert preset["output"]["filter#1"]["frequency"] == 800.0
        assert preset["output"]["reverberation"]["decay-time"] == 8.5
        assert preset["output"]["reverberation"]["amount"] >= 0.75

    def test_multi_frame_emission_target(self) -> None:
        rack = build_automation_rack()
        board = Board.from_chain("sweep_board", "spatial:radius=25^5000@4")
        frames = board.resolve(rack)
        assert len(frames) == 4

        emitted_json = emit("easyeffects", board, rack, frames)
        data = json.loads(emitted_json)
        assert isinstance(data, list)
        assert len(data) == 4
        assert data[0]["output"]["reverberation"]["room-size"] in ["Small", "Medium", "Large"]

    def test_render_load_commands(self) -> None:
        cmd_native = EasyEffectsPresetGenerator.render_load_command("xobpm_sunrise")
        assert cmd_native == "easyeffects -l 'xobpm_sunrise'"

        cmd_flatpak = EasyEffectsPresetGenerator.render_load_command("xobpm_sunrise", flatpak=True)
        assert cmd_flatpak == "flatpak run com.github.wwmm.easyeffects -l 'xobpm_sunrise'"


class TestPipeWireLinkManager:
    """Validates generation of idempotent PipeWire pw-link routing commands."""

    def test_failover_and_restore_plan_generation(self) -> None:
        failover = PipeWireLinkManager.build_failover_plan(
            app_source="xobpm_synth",
            primary_sink="alsa_output.pci-primary",
            fallback_sink="alsa_output.pci-fallback",
        )
        assert len(failover) == 4
        assert any("pw-link -d xobpm_synth:output_FL alsa_output.pci-primary:playback_FL" in c for c in failover)
        assert any("pw-link xobpm_synth:output_FL alsa_output.pci-fallback:playback_FL" in c for c in failover)

        restore = PipeWireLinkManager.build_restore_plan(
            app_source="xobpm_synth",
            primary_sink="alsa_output.pci-primary",
            fallback_sink="alsa_output.pci-fallback",
        )
        assert len(restore) == 4
        assert any("pw-link -d xobpm_synth:output_FL alsa_output.pci-fallback:playback_FL" in c for c in restore)
        assert any("pw-link xobpm_synth:output_FL alsa_output.pci-primary:playback_FL" in c for c in restore)
