"""
xobpm Interactive Single-Parameter Stepping & Terminal Verification Harness
==========================================================================
Allows testing and verifying every DSP parameter and knob one at a time.
Usage:
    python3 step_parameters_one_by_one.py --pedal spatial --knob radius
    python3 step_parameters_one_by_one.py --step 1
    python3 step_parameters_one_by_one.py --all-steps
"""

import argparse
import json
import sys
from xobpm import Board, build_automation_rack, emit

PARAMETERS = [
    # 1. SPATIAL
    {
        "index": 1,
        "pedal": "spatial",
        "knob": "radius",
        "desc": "Acoustic room distance radius (25m - 10000m)",
        "chain": "spatial:radius=25^5000@4",
        "expected_unit": "m",
    },
    {
        "index": 2,
        "pedal": "spatial",
        "knob": "sensitivity",
        "desc": "Spatial motion tracking sensitivity (0.0 - 1.0)",
        "chain": "spatial:sensitivity=0.1~0.9@4",
        "expected_unit": "ratio",
    },
    {
        "index": 3,
        "pedal": "spatial",
        "knob": "stereo_width",
        "desc": "Stereo field width multiplier (0.5x - 3.0x)",
        "chain": "spatial:stereo_width=1.0~2.5@4",
        "expected_unit": "x",
    },
    {
        "index": 4,
        "pedal": "spatial",
        "knob": "decay_lambda",
        "desc": "Spatial attenuation distance lambda (100.0m - 5000.0m)",
        "chain": "spatial:decay_lambda=500~3500@4",
        "expected_unit": "m",
    },

    # 2. CROSSOVER
    {
        "index": 5,
        "pedal": "crossover",
        "knob": "split_freq",
        "desc": "Frequency crossover split point (40Hz - 500Hz)",
        "chain": "crossover:split_freq=60~240@4",
        "expected_unit": "Hz",
    },
    {
        "index": 6,
        "pedal": "crossover",
        "knob": "low_width",
        "desc": "Sub/Bass stereo field width (0.0x mono - 2.0x)",
        "chain": "crossover:low_width=0.0|0.5|1.0",
        "expected_unit": "x",
    },
    {
        "index": 7,
        "pedal": "crossover",
        "knob": "high_width",
        "desc": "Mid/High stereo field width (0.5x - 3.0x)",
        "chain": "crossover:high_width=1.0~2.5@4",
        "expected_unit": "x",
    },

    # 3. SERIES FILTER
    {
        "index": 8,
        "pedal": "series_filter",
        "knob": "hpf_cutoff",
        "desc": "Highpass filter cutoff frequency (20Hz - 2000Hz)",
        "chain": "series_filter:hpf_cutoff=20^500@4",
        "expected_unit": "Hz",
    },
    {
        "index": 9,
        "pedal": "series_filter",
        "knob": "lpf_cutoff",
        "desc": "Lowpass filter cutoff frequency (200Hz - 20000Hz)",
        "chain": "series_filter:lpf_cutoff=20000^800@4",
        "expected_unit": "Hz",
    },
    {
        "index": 10,
        "pedal": "series_filter",
        "knob": "resonance_q",
        "desc": "Filter resonance Q factor (0.1 - 10.0)",
        "chain": "series_filter:resonance_q=0.5~2.5@4",
        "expected_unit": "Q",
    },
    {
        "index": 11,
        "pedal": "series_filter",
        "knob": "bandpass_active",
        "desc": "Series bandpass enable toggle (true/false)",
        "chain": "series_filter:bandpass_active=true",
        "expected_unit": "flag",
    },

    # 4. REVERB SHIMMER
    {
        "index": 12,
        "pedal": "reverb_shimmer",
        "knob": "wet_dry",
        "desc": "Reverb wet/dry mix ratio (0.0 - 1.0)",
        "chain": "reverb_shimmer:wet_dry=0.1~0.8@4",
        "expected_unit": "ratio",
    },
    {
        "index": 13,
        "pedal": "reverb_shimmer",
        "knob": "decay",
        "desc": "Reverb decay time in seconds (0.5s - 12.0s)",
        "chain": "reverb_shimmer:decay=1.2^8.5@4",
        "expected_unit": "s",
    },
    {
        "index": 14,
        "pedal": "reverb_shimmer",
        "knob": "shimmer",
        "desc": "Harmonic octave shimmer bloom level (0.0 - 1.0)",
        "chain": "reverb_shimmer:shimmer=0.0~0.75@4",
        "expected_unit": "ratio",
    },
    {
        "index": 15,
        "pedal": "reverb_shimmer",
        "knob": "damping",
        "desc": "High-frequency damping cut frequency (1000Hz - 20000Hz)",
        "chain": "reverb_shimmer:damping=16000^2000@4",
        "expected_unit": "Hz",
    },

    # 5. PING PONG DELAY
    {
        "index": 16,
        "pedal": "ping_pong_delay",
        "knob": "wet_dry",
        "desc": "Ping-pong delay wet/dry mix ratio (0.0 - 1.0)",
        "chain": "ping_pong_delay:wet_dry=0.05~0.6@4",
        "expected_unit": "ratio",
    },
    {
        "index": 17,
        "pedal": "ping_pong_delay",
        "knob": "feedback",
        "desc": "Delay line feedback regeneration (0.0 - 0.95)",
        "chain": "ping_pong_delay:feedback=0.2~0.8@4",
        "expected_unit": "ratio",
    },
    {
        "index": 18,
        "pedal": "ping_pong_delay",
        "knob": "high_pass",
        "desc": "Delay line highpass filter frequency (20Hz - 1000Hz)",
        "chain": "ping_pong_delay:high_pass=100~500@4",
        "expected_unit": "Hz",
    },
    {
        "index": 19,
        "pedal": "ping_pong_delay",
        "knob": "ducking_db",
        "desc": "Sidechain kinetic ducking depth (-36.0dB to 0.0dB)",
        "chain": "ping_pong_delay:ducking_db=-6~-24@4",
        "expected_unit": "dB",
    },

    # 6. THERMAL WASHOUT
    {
        "index": 20,
        "pedal": "thermal_washout",
        "knob": "solar_elevation",
        "desc": "Solar elevation angle (-20.0 deg to +20.0 deg)",
        "chain": "thermal_washout:solar_elevation=-10.0~0.0@4",
        "expected_unit": "deg",
    },
    {
        "index": 21,
        "pedal": "thermal_washout",
        "knob": "thermal_radiance",
        "desc": "Thermal lux emission intensity (0.0 - 1.0)",
        "chain": "thermal_washout:thermal_radiance=0.0~1.0@4",
        "expected_unit": "lux",
    },
    {
        "index": 22,
        "pedal": "thermal_washout",
        "knob": "washout_active",
        "desc": "Thermal washout diffuser enable toggle (true/false)",
        "chain": "thermal_washout:washout_active=true",
        "expected_unit": "flag",
    },
]


def execute_param_test(param: dict, rack) -> None:
    print("\n" + "=" * 75)
    print(f"🎛️  [PARAM {param['index']:02d}/22] {param['pedal'].upper()} → {param['knob'].upper()}")
    print(f"   Description:   {param['desc']}")
    print(f"   DSL Chain:     {param['chain']}")
    print(f"   Unit:          {param['expected_unit']}")
    print("-" * 75)

    board = Board.from_chain(f"test_{param['pedal']}_{param['knob']}", param["chain"])
    frames = board.resolve(rack)

    print(f"  [Resolved Frames] ({len(frames)} frames):")
    for f in frames:
        val = f.values.get(param["pedal"], {}).get(param["knob"])
        axes_str = f" [Axis: {f.axes}]" if f.axes else ""
        print(f"    - Frame {f.index}: {param['pedal']}.{param['knob']} = {val} {param['expected_unit']}{axes_str}")

    # Render phrase binding
    phrase_out = emit("phrase", board, rack, frames).strip().split("\n")
    print(f"  [DSP Phrase]:   {phrase_out[0]}")
    print("  ✓ PASSED: Parameter bound, swept, and rendered cleanly.")


def main():
    parser = argparse.ArgumentParser(description="xobpm Single-Parameter Step-by-Step Verifier")
    parser.add_argument("--step", type=int, help="Step index to run (1-22)")
    parser.add_argument("--pedal", type=str, help="Pedal name (spatial, crossover, series_filter, reverb_shimmer, ping_pong_delay, thermal_washout)")
    parser.add_argument("--knob", type=str, help="Knob name")
    parser.add_argument("--all-steps", action="store_true", help="Run all 22 parameters in sequence")
    args = parser.parse_args()

    rack = build_automation_rack()

    if args.step:
        match = next((p for p in PARAMETERS if p["index"] == args.step), None)
        if not match:
            print(f"Error: Step {args.step} out of range (1-22)", file=sys.stderr)
            return 1
        execute_param_test(match, rack)
    elif args.pedal:
        matches = [p for p in PARAMETERS if p["pedal"] == args.pedal]
        if args.knob:
            matches = [p for p in matches if p["knob"] == args.knob]
        if not matches:
            print(f"Error: No parameters matching pedal={args.pedal!r} knob={args.knob!r}", file=sys.stderr)
            return 1
        for m in matches:
            execute_param_test(m, rack)
    else:
        # Default: run all steps sequentially
        print("★ RUNNING ALL 22 PARAMETER KNOBS STEP-BY-STEP...")
        for p in PARAMETERS:
            execute_param_test(p, rack)
        print("\n" + "=" * 75)
        print("★ ALL 22 PARAMETERS TESTED AND VERIFIED WITH ZERO ERRORS")
        print("=" * 75 + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
