"""xobpm.dsp_adapter — EasyEffects & PipeWire Native DSP Emission Adapters.

Translates xobpm parameter frames (spatial, filters, reverb, delays, crossover)
into valid EasyEffects preset JSON files and PipeWire audio routing commands.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .board import Board, Frame
from .pedal import Rack


@dataclass(frozen=True)
class EasyEffectsPluginConfig:
    """Standardized representation of an EasyEffects audio plugin block."""

    plugin_type: str
    enabled: bool
    parameters: dict[str, Any]


class EasyEffectsPresetGenerator:
    """Generates standard EasyEffects JSON output presets from resolved xobpm frames."""

    @staticmethod
    def frame_to_preset(frame: Frame, preset_name: str = "xobpm_master") -> dict[str, Any]:
        """Maps a concrete resolved xobpm Frame to an EasyEffects preset structure."""
        vals = frame.values

        # 1. Filter parameters (series_filter)
        filter_vals = vals.get("series_filter", {})
        hpf_cutoff = float(filter_vals.get("hpf_cutoff", 20.0))
        lpf_cutoff = float(filter_vals.get("lpf_cutoff", 20000.0))
        q_factor = float(filter_vals.get("resonance_q", 0.707))

        # 2. Reverb parameters (reverb_shimmer)
        reverb_vals = vals.get("reverb_shimmer", {})
        decay_s = float(reverb_vals.get("decay", 2.4))
        wet_mix = float(reverb_vals.get("wet_dry", reverb_vals.get("wet", 0.20)))
        damping_hz = float(reverb_vals.get("damping", 16000.0))

        # 3. Spatial parameters (spatial)
        spatial_vals = vals.get("spatial", {})
        radius_m = float(spatial_vals.get("radius", 2500.0))
        stereo_width = float(spatial_vals.get("stereo_width", 1.0))

        # 4. Thermal Washout parameters (thermal_washout)
        washout_vals = vals.get("thermal_washout", {})
        washout_radiance = float(washout_vals.get("radiance", 0.0))

        # EasyEffects JSON Preset Schema
        preset: dict[str, Any] = {
            "output": {
                "blocklist": [],
                "plugins_order": [
                    "stereo_tools",
                    "filter#0",
                    "filter#1",
                    "reverberation",
                ],
                "stereo_tools": {
                    "bypass": False,
                    "stereo_width": stereo_width,
                    "balance": 0.0,
                    "mute_l": False,
                    "mute_r": False,
                },
                "filter#0": {
                    "bypass": False,
                    "mode": "Highpass",
                    "frequency": hpf_cutoff,
                    "q": q_factor,
                    "slope": "12 dB/oct",
                },
                "filter#1": {
                    "bypass": False,
                    "mode": "Lowpass",
                    "frequency": lpf_cutoff,
                    "q": q_factor,
                    "slope": "12 dB/oct",
                },
                "reverberation": {
                    "bypass": False,
                    "decay-time": decay_s,
                    "amount": round(wet_mix + (washout_radiance * 0.4), 3),
                    "hf-damping": damping_hz,
                    "room-size": "Large" if radius_m > 3000 else "Medium",
                },
            },
            "_metadata": {
                "generator": "xobpm.dsp_adapter",
                "preset_name": preset_name,
                "frame_index": frame.index,
                "axes": frame.axes,
            },
        }
        return preset

    @classmethod
    def emit_presets(cls, board: Board, rack: Rack, frames: list[Frame]) -> str:
        """Emits all resolved frames as an array of EasyEffects preset documents."""
        presets = [cls.frame_to_preset(f, preset_name=f"{board.name}_frame_{f.index}") for f in frames]
        return json.dumps(presets, indent=2, sort_keys=True) + "\n"

    @staticmethod
    def render_load_command(preset_name: str, flatpak: bool = False) -> str:
        """Returns the non-mutating shell command to trigger EasyEffects preset load."""
        if flatpak:
            return f"flatpak run com.github.wwmm.easyeffects -l {preset_name!r}"
        return f"easyeffects -l {preset_name!r}"


class PipeWireLinkManager:
    """Generates deterministic PipeWire pw-link routing commands for circuit safe rerouting."""

    @staticmethod
    def build_failover_plan(
        app_source: str = "xobpm-playback",
        primary_sink: str = "alsa_output.pci-primary",
        fallback_sink: str = "alsa_output.pci-fallback",
    ) -> list[str]:
        """Returns the list of idempotent shell commands to disconnect primary and connect fallback."""
        return [
            f"pw-link -d {app_source}:output_FL {primary_sink}:playback_FL",
            f"pw-link -d {app_source}:output_FR {primary_sink}:playback_FR",
            f"pw-link {app_source}:output_FL {fallback_sink}:playback_FL",
            f"pw-link {app_source}:output_FR {fallback_sink}:playback_FR",
        ]

    @staticmethod
    def build_restore_plan(
        app_source: str = "xobpm-playback",
        primary_sink: str = "alsa_output.pci-primary",
        fallback_sink: str = "alsa_output.pci-fallback",
    ) -> list[str]:
        """Returns the list of idempotent shell commands to restore routing to primary sink."""
        return [
            f"pw-link -d {app_source}:output_FL {fallback_sink}:playback_FL",
            f"pw-link -d {app_source}:output_FR {fallback_sink}:playback_FR",
            f"pw-link {app_source}:output_FL {primary_sink}:playback_FL",
            f"pw-link {app_source}:output_FR {primary_sink}:playback_FR",
        ]
