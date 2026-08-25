"""Scope synthesis: resolve a two-scope arrangement and verify it numerically.

This is a *measurement* script, not a demo. It builds the intro/body scope pair
as real boards, resolves them against the real studio rack, computes the timing
and envelope layers from ``xobpm.placement``, and then **audits** the result.
Every audit is a claim that can fail; the script exits non-zero when one does,
so it works as a gate rather than a printer.

The audits exist because they caught real defects during authoring:

* ``over-unity`` — a first pass at the intro envelope peaked at 1.120. A curve
  used as a normalised modulation depth must stay within [0, 1] or it clips.
* ``discontinuity`` — the same pass jumped 0.09 -> 1.12 between adjacent steps,
  because ``shape="sine"`` makes each ADSR phase a *bump* (sin(pi*t) rises and
  falls inside the phase) rather than a ramp. ``shape="linear"`` is what gives
  a monotonic attack.
* ``frame cap`` — the first intro chain resolved to 416 frames against a cap of
  256. ``Board.resolve`` refuses rather than truncating, and names the
  contributing axes; that refusal is the measurement.

Run::

    unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache"
    uv run python scripts/scope_synthesis.py
"""

from __future__ import annotations

import json
import sys
from math import gcd

from xobpm.api import build_studio_rack
from xobpm.board import Board
from xobpm.emit import emit
from xobpm.placement import (
    AutomationCurve,
    CurveSweep,
    division_seconds,
    place_sequence,
)

# ── arrangement constants ────────────────────────────────────────────────────
BPM = 120.0
DIVISION = "16"
LOOP_STEPS = 13  # the 13/16 loop: 13 steps of a 16th grid
BAR_STEPS = 16
BODY_ONSET_STEP = 17  # body scope begins here (1-indexed)
REVERB_TAIL_S = 2.8
LEAD_BIAS = 0.25

# ── the two scopes, as chain DSL ─────────────────────────────────────────────
# hpf starts at its 20 Hz floor and builds exponentially; `^` is ExpSweep, which
# is the right curve for a frequency axis and matches how automation.py's own
# preset boards sweep cutoffs. thermal_washout is held off throughout.
INTRO_CHAIN = (
    "series_filter:hpf_cutoff=20^400@13,lpf_cutoff=20000,resonance_q=0.707,bandpass_active=false"
    "/thermal_washout:washout_active=false,solar_elevation=-8,thermal_radiance=0"
    "/spatial:radius=25^800@4,stereo_width=1.0~2.0@2,sensitivity=0.95,decay_lambda=1200"
    "/crossover:split_freq=120,low_width=1.0,high_width=1.0~2.5@2"
    "/reverb_shimmer:wet_dry=0.35,decay=2.8,shimmer=0.3,damping=16000"
)

# The loop drops out: hpf falls back to its floor, spatial/crossover freeze at
# the values the intro expanded them to, and the reverb tail is what carries
# the transition across the boundary.
BODY_CHAIN = (
    "series_filter:hpf_cutoff=400^20@8,lpf_cutoff=20000,resonance_q=0.707,bandpass_active=false"
    "/thermal_washout:washout_active=false,solar_elevation=-8,thermal_radiance=0"
    "/spatial:radius=800,stereo_width=2.0,sensitivity=0.95,decay_lambda=1200"
    "/crossover:split_freq=120,low_width=1.0,high_width=2.5"
    "/reverb_shimmer:wet_dry=0.55~0.15@4,decay=6.0,shimmer=0.6,damping=16000"
)

# ── envelope variants ────────────────────────────────────────────────────────
# durations are (attack, decay, sustain, release) as fractions of the loop.
# shape="linear" makes each phase a ramp; "sine" makes it a bump — see module
# docstring. weights scale the ramp, biases set where the phase starts.
INTRO_CURVE = AutomationCurve(
    shape="linear",
    durations=(0.60, 0.20, 0.15, 0.05),  # slow build, hold, fast sweep, rest
    weights=(1.0, 0.0, -1.0, 0.0),
    biases=(0.0, 1.0, 1.0, 0.0),
)
BODY_CURVE = AutomationCurve(
    shape="linear",
    durations=(0.05, 0.10, 0.70, 0.15),  # high attack, low decay, sustained
    weights=(1.0, -0.15, 0.0, -0.85),
    biases=(0.0, 1.0, 0.85, 0.85),
)


class AuditFailure(Exception):
    """A numeric claim this script makes about the arrangement did not hold."""


def audit_envelope(name: str, curve: AutomationCurve, n: int) -> list[float]:
    """Return the curve's values, raising if they are not usable as a depth.

    Raises:
        AuditFailure: the curve leaves [0, 1], or its attack is not monotonic.
    """
    values = CurveSweep(curve=curve, n=n).values()
    peak = max(values)
    if peak > 1.0 + 1e-9:
        raise AuditFailure(f"{name}: peak {peak:.3f} exceeds unity — would clip")
    if min(values) < -1e-9:
        raise AuditFailure(f"{name}: minimum {min(values):.3f} is negative")

    attack_steps = int(curve.durations[0] * n)
    attack = values[:attack_steps]
    if any(attack[i] > attack[i + 1] + 1e-9 for i in range(len(attack) - 1)):
        raise AuditFailure(f"{name}: attack phase is not monotonic — {attack}")
    return values


def main() -> int:
    rack = build_studio_rack()
    step_s = division_seconds(DIVISION, BPM)
    failures: list[str] = []

    print("=" * 68)
    print("SCOPE SYNTHESIS — measured, not asserted")
    print("=" * 68)

    # ── mutation posture ────────────────────────────────────────────────────
    mutating = [p.name for p in rack.pedals.values() if p.effective_mutates]
    print(f"\nrack: {len(rack.pedals)} pedals, mutating = {mutating or 'none'}")
    print("  (all built-in automation pedals are mutates=False, so every frame")
    print("   below executes rather than defers — verify before assuming otherwise)")

    # ── frame resolution ────────────────────────────────────────────────────
    print("\n" + "-" * 68)
    print("FRAME RESOLUTION")
    print("-" * 68)
    for label, chain in (("intro", INTRO_CHAIN), ("body", BODY_CHAIN)):
        board = Board.from_chain(label, chain)
        try:
            frames = board.resolve(rack)
        except Exception as exc:  # noqa: BLE001 — the refusal *is* the measurement
            failures.append(f"{label} did not resolve: {exc}")
            print(f"  {label:<6} REFUSED — {exc}")
            continue
        pct = len(frames) / 256 * 100
        print(f"  {label:<6} {len(frames):>4} frames  ({pct:.1f}% of the 256 cap)")

    # ── timing ──────────────────────────────────────────────────────────────
    print("\n" + "-" * 68)
    print(f"TIMING — division {DIVISION} @ {BPM:g} bpm")
    print("-" * 68)
    print(f"  step            {step_s * 1000:.1f} ms")
    print(f"  {LOOP_STEPS}-step loop    {LOOP_STEPS * step_s:.4f} s   (intro scope)")
    print(f"  {BAR_STEPS}-step bar     {BAR_STEPS * step_s:.4f} s")
    print(
        f"  step {BODY_ONSET_STEP} onset   {(BODY_ONSET_STEP - 1) * step_s:.4f} s   (body scope)"
    )

    lcm = LOOP_STEPS * BAR_STEPS // gcd(LOOP_STEPS, BAR_STEPS)
    print(
        f"\n  loop vs bar: {BAR_STEPS - LOOP_STEPS} steps short per bar; realigns after"
        f" {lcm} steps = {lcm // BAR_STEPS} bars = {lcm * step_s:.2f} s"
    )
    print(f"  ({lcm // LOOP_STEPS} loop repeats per realignment cycle)")
    print("  same principle as placement.DOTTED_CYCLE, which realigns every 3 bars.")

    # ── tail-led placement ──────────────────────────────────────────────────
    placed = place_sequence(
        LOOP_STEPS,
        division=DIVISION,
        bpm=BPM,
        tail_s=REVERB_TAIL_S,
        lead_bias=LEAD_BIAS,
    )
    lead_ms = placed[0].lead_s * 1000
    print(
        f"\n  tail-led placement (tail={REVERB_TAIL_S}s, lead_bias={LEAD_BIAS}):"
        f" every hit leads its grid position by {lead_ms:.2f} ms"
    )
    print(f"  saturation = {placed[0].saturation:.3f} (constant: tail is constant)")

    # ── envelopes ───────────────────────────────────────────────────────────
    print("\n" + "-" * 68)
    print("ENVELOPES (AutomationCurve, 4-phase)")
    print("-" * 68)
    for name, curve in (("intro", INTRO_CURVE), ("body", BODY_CURVE)):
        try:
            values = audit_envelope(name, curve, LOOP_STEPS)
        except AuditFailure as exc:
            failures.append(str(exc))
            print(f"  {name:<6} AUDIT FAILED — {exc}")
            continue
        a, d, s, r = curve.durations
        span = LOOP_STEPS * step_s * 1000
        print(
            f"  {name:<6} A/D/S/R = {a * span:.0f}/{d * span:.0f}/"
            f"{s * span:.0f}/{r * span:.0f} ms   peak {max(values):.3f}"
        )
        print(f"         {[round(v, 2) for v in values]}")

    # ── EasyEffects emit audits ─────────────────────────────────────────────
    print("\n" + "-" * 68)
    print("EASYEFFECTS EMIT — adaptive stack + radiance lookup")
    print("-" * 68)

    # 1) Radiance drives the wet mix. An earlier revision looked up 'radiance'
    #    (the knob is 'thermal_radiance') and never normalised lux to a ratio;
    #    driving the knob to its ceiling had to move `amount` measurably.
    radiance_chain = (
        "thermal_washout:thermal_radiance=1000,washout_active=false,solar_elevation=-8"
        "/reverb_shimmer:wet_dry=0.4,decay=2.0,shimmer=0.0,damping=16000"
    )
    board = Board.from_chain("radiance-probe", radiance_chain)
    doc = json.loads(emit("easyeffects", board, rack, board.resolve(rack)))[0]
    amount = doc["output"]["reverberation"]["amount"]
    if amount <= 0.4 + 1e-9:
        failures.append(
            f"easyeffects: radiance at ceiling did not raise wet mix "
            f"(amount={amount}, wet_dry=0.4)"
        )
    if amount > 1.0 + 1e-9:
        failures.append(f"easyeffects: wet mix exceeds unity ({amount})")
    print(f"  radiance 1000lux + wet 0.4 -> amount {amount}  (must be > 0.4 and <= 1.0)")

    # 2) Adaptive stack. A board that names only one pedal must still emit the
    #    full plugin set — absent pedals bypassed, not dropped — so the
    #    document's shape stays stable across frames.
    sparse = Board.from_chain("sparse", "spatial:radius=200")
    doc = json.loads(emit("easyeffects", rack=rack, board=sparse, frames=sparse.resolve(rack)))[0]
    order = doc["output"]["plugins_order"]
    for req in ("stereo_tools", "filter#0", "filter#1", "reverberation"):
        if req not in order:
            failures.append(f"easyeffects: adaptive stack missing '{req}' when pedal absent")
    if not doc["output"]["filter#0"]["bypass"]:
        failures.append("easyeffects: filter#0 must bypass when series_filter is absent")
    if not doc["output"]["reverberation"]["bypass"]:
        failures.append("easyeffects: reverberation must bypass when reverb_shimmer + washout absent")
    if "delay" in order:
        failures.append("easyeffects: delay must be absent when ping_pong_delay is not in the chain")
    print(f"  spatial-only chain -> plugins_order {order}")
    print(
        f"  filter#0 bypass={doc['output']['filter#0']['bypass']}, "
        f"reverberation bypass={doc['output']['reverberation']['bypass']}"
    )

    # ── verdict ─────────────────────────────────────────────────────────────
    print("\n" + "=" * 68)
    if failures:
        print(f"FAILED — {len(failures)} audit(s) did not hold:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("OK — every audit held.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
