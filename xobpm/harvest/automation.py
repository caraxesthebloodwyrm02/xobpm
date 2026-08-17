"""Harvest adapter for native xobpm automation and DSP telemetry pedals."""

from __future__ import annotations

from ..automation import build_automation_rack
from ..pedal import Rack


def harvest_automation() -> Rack:
    """Harvests all native automation and DSP telemetry pedals.

    Produces the standard 6-pedal DSP rack:
      * spatial (radius, sensitivity, stereo_width, decay_lambda)
      * crossover (split_freq, low_width, high_width)
      * series_filter (hpf_cutoff, lpf_cutoff, resonance_q, bandpass_active)
      * reverb_shimmer (wet_dry, decay, shimmer, damping)
      * ping_pong_delay (wet_dry, feedback, high_pass, ducking_db)
      * thermal_washout (solar_elevation, thermal_radiance, washout_active)
    """
    rack = build_automation_rack()
    for pedal in rack.pedals.values():
        object.__setattr__(pedal, "source", "automation")
    return rack
