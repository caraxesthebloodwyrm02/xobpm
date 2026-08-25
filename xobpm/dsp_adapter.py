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

    #: Lux ceiling for ``thermal_washout.thermal_radiance``, mirroring that knob's
    #: ``hi``. Radiance is normalised against this before it contributes to a wet
    #: mix, because ``amount`` is a 0-1 ratio and lux is not.
    RADIANCE_FULL_SCALE_LUX = 1000.0

    #: How much fully-saturated radiance may add to the reverb wet mix.
    RADIANCE_WET_CONTRIBUTION = 0.4

    @staticmethod
    def frame_to_preset(frame: Frame, preset_name: str = "xobpm_master") -> dict[str, Any]:
        """Maps a concrete resolved xobpm Frame to an EasyEffects preset structure.

        The plugin stack is **adaptive**: a plugin whose source pedal is absent
        from this frame is emitted at its transparent setting with
        ``bypass: true``, rather than being dropped. Dropping would change the
        document's shape frame to frame; bypassing keeps the shape stable while
        still saying honestly that the pedal contributed nothing. ``delay`` is
        appended only when ``ping_pong_delay`` is actually present, since there
        is no transparent-but-present delay worth carrying otherwise.
        """
        cls = EasyEffectsPresetGenerator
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
        #
        # The knob is `thermal_radiance`, not `radiance`. An earlier revision
        # looked up the latter, so this term silently resolved to 0.0 for every
        # frame ever emitted — verified by driving the knob to its 1000 lux
        # ceiling and watching `amount` stay put. Normalising matters as much as
        # the key: lux is 0-1000 and `amount` is a ratio, so the raw value would
        # have pushed `amount` to ~400.
        washout_vals = vals.get("thermal_washout", {})
        radiance_lux = float(washout_vals.get("thermal_radiance", 0.0))
        radiance_norm = min(1.0, max(0.0, radiance_lux / cls.RADIANCE_FULL_SCALE_LUX))
        wet_total = min(1.0, wet_mix + radiance_norm * cls.RADIANCE_WET_CONTRIBUTION)

        # 5. Crossover — no EasyEffects plugin in this stack makes a band mono
        # below a frequency, so the split is carried as a boundary marker and in
        # metadata rather than being faked with a plugin that does something
        # else. high_width is what actually reaches the stereo stage.
        crossover_vals = vals.get("crossover", {})
        split_freq = float(crossover_vals.get("split_freq", 0.0)) or None
        high_width = float(crossover_vals.get("high_width", 1.0))

        # 6. Delay (ping_pong_delay) — previously unmapped entirely.
        delay_vals = vals.get("ping_pong_delay", {})

        order = ["stereo_tools", "filter#0", "filter#1", "reverberation"]
        output: dict[str, Any] = {
            "blocklist": [],
            "plugins_order": order,
            "stereo_tools": {
                "bypass": not (spatial_vals or crossover_vals),
                "stereo_width": round(stereo_width * high_width, 4),
                "balance": 0.0,
                "mute_l": False,
                "mute_r": False,
            },
            "filter#0": {
                "bypass": not filter_vals,
                "mode": "Highpass",
                "frequency": hpf_cutoff,
                "q": q_factor,
                "slope": "12 dB/oct",
            },
            "filter#1": {
                "bypass": not filter_vals,
                "mode": "Lowpass",
                "frequency": lpf_cutoff,
                "q": q_factor,
                "slope": "12 dB/oct",
            },
            "reverberation": {
                "bypass": not (reverb_vals or washout_vals),
                "decay-time": decay_s,
                "amount": round(wet_total, 3),
                "hf-damping": damping_hz,
                "room-size": "Large" if radius_m > 3000 else "Medium",
            },
        }

        if delay_vals:
            order.append("delay")
            output["delay"] = {
                "bypass": False,
                "wet": float(delay_vals.get("wet_dry", 0.0)),
                "feedback": float(delay_vals.get("feedback", 0.0)),
                "highpass-freq": float(delay_vals.get("high_pass", 20.0)),
                "ducking-db": float(delay_vals.get("ducking_db", 0.0)),
            }

        return {
            "output": output,
            "_metadata": {
                "generator": "xobpm.dsp_adapter",
                "preset_name": preset_name,
                "frame_index": frame.index,
                "axes": frame.axes,
                "pedals_present": sorted(vals),
                "crossover_split_hz": split_freq,
            },
        }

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
