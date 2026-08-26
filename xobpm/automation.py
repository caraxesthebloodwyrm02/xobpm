"""xobpm Automation & DSP Telemetry Extensions.

Embeds spatial proximity, frequency-split crossover, granular FX sweeps,
series filtering, and solar ephemeris thermal washout directly into xobpm's
pedal and board abstractions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, cast

from .binding import PhraseBinding
from .board import Board, Frame
from .callables import FxError, executable_report, fx_pedal
from .emit import emit_plan
from .knob import Knob
from .pedal import Pedal, Rack
from .run import FrameResult, run_frames

# ==============================================================================
# Built-in Automation Pedals with Standard Phrase / DSP Bindings
# ==============================================================================

def make_spatial_pedal() -> Pedal:
    """Creates the Spatial Proximity & Soundstage Modulator Pedal."""
    return Pedal(
        name="spatial",
        doc="Controls spatial radius expansion, modulated sensitivity, and stereo soundstage width.",
        knobs=(
            Knob("radius", kind="float", lo=10.0, hi=10000.0, default=25.0, unit="m", doc="Spatial radius envelope (extended)"),
            Knob("sensitivity", kind="float", lo=0.0, hi=1.0, default=0.95, unit="ratio", doc="Decay sensitivity factor"),
            Knob("stereo_width", kind="float", lo=1.0, hi=3.0, default=1.0, unit="x", doc="Stereo field soundstage width"),
            Knob("decay_lambda", kind="float", lo=100.0, hi=5000.0, default=1200.0, unit="m", doc="Spatial attenuation lambda"),
        ),
        binding=PhraseBinding(template="spatial:radius={radius}m,sens={sensitivity},width={stereo_width}x", dialect="dsp"),
    )


def make_crossover_pedal() -> Pedal:
    """Creates the Sub-Anchor Frequency-Split Crossover Pedal."""
    return Pedal(
        name="crossover",
        doc="Splits audio spectrum at split_freq to anchor sub-bass in mono while expanding high-band spatial width.",
        knobs=(
            Knob("split_freq", kind="float", lo=20.0, hi=500.0, default=120.0, unit="Hz", doc="Crossover frequency"),
            Knob(
                "low_width",
                kind="float",
                lo=0.0,
                hi=1.0,
                default=1.0,
                unit="x",
                doc=(
                    "Low-band sub stereo width. Polarity is INVERTED (opposite) relative to "
                    "its 'x'-unit siblings stereo_width/high_width: there, larger x means "
                    "wider (1.0=neutral..3.0=widest). Here, larger x means narrower "
                    "(1.0=mono punch/narrowest..0.0=widest)."
                ),
            ),
            Knob("high_width", kind="float", lo=1.0, hi=3.0, default=1.0, unit="x", doc="High-band diffusion width"),
        ),
        binding=PhraseBinding(template="crossover:split={split_freq}Hz,low={low_width}x,high={high_width}x", dialect="dsp"),
    )


def make_filter_pedal() -> Pedal:
    """Creates the Series High-Pass & Low-Pass Surgical Isolation Filter Pedal."""
    return Pedal(
        name="series_filter",
        doc="Wires HPF and LPF in series for harmonic isolation and bandpass shaping.",
        knobs=(
            Knob("hpf_cutoff", kind="float", lo=20.0, hi=20000.0, default=20.0, unit="Hz", doc="High-pass filter cutoff (low cut)"),
            Knob("lpf_cutoff", kind="float", lo=20.0, hi=20000.0, default=20000.0, unit="Hz", doc="Low-pass filter cutoff (high cut)"),
            Knob("resonance_q", kind="float", lo=0.1, hi=10.0, default=0.707, unit="Q", doc="Filter resonance factor"),
            Knob("bandpass_active", kind="bool", default=False, doc="Enable series bandpass isolation"),
        ),
        binding=PhraseBinding(template="filter:HPF={hpf_cutoff}Hz,LPF={lpf_cutoff}Hz,Q={resonance_q},series={bandpass_active}", dialect="dsp"),
    )


def make_reverb_pedal() -> Pedal:
    """Creates the Shimmer & Diffusion Reverb Pedal."""
    return Pedal(
        name="reverb_shimmer",
        doc="Shimmer reverb with exponential decay and high-frequency damping.",
        knobs=(
            Knob("wet_dry", kind="float", lo=0.0, hi=1.0, default=0.0, unit="ratio", doc="Wet/Dry mix balance"),
            Knob("decay", kind="float", lo=0.5, hi=12.0, default=1.2, unit="s", doc="Reverb decay time in seconds"),
            Knob("shimmer", kind="float", lo=0.0, hi=1.0, default=0.0, unit="ratio", doc="Harmonic octave shimmer bloom"),
            Knob("damping", kind="float", lo=1000.0, hi=20000.0, default=16000.0, unit="Hz", doc="High-cut damping frequency"),
        ),
        binding=PhraseBinding(template="reverb:wet={wet_dry},decay={decay}s,shimmer={shimmer}", dialect="dsp"),
    )


def make_delay_pedal() -> Pedal:
    """Creates the Ping-Pong Delay with Kinetic Ducking Pedal."""
    return Pedal(
        name="ping_pong_delay",
        doc="Ping-pong delay with sub-beat subdivisions and kinetic sidechain ducking.",
        knobs=(
            Knob("wet_dry", kind="float", lo=0.0, hi=1.0, default=0.0, unit="ratio", doc="Wet/Dry mix balance"),
            Knob("feedback", kind="float", lo=0.0, hi=0.98, default=0.30, unit="ratio", doc="Delay feedback regeneration"),
            Knob("high_pass", kind="float", lo=20.0, hi=5000.0, default=350.0, unit="Hz", doc="Delay line high-pass filter"),
            Knob("ducking_db", kind="float", lo=-36.0, hi=0.0, default=0.0, unit="dB", doc="Sidechain transient ducking"),
        ),
        binding=PhraseBinding(template="delay:wet={wet_dry},fb={feedback},duck={ducking_db}dB", dialect="dsp"),
    )


def make_thermal_washout_pedal() -> Pedal:
    """Creates the Ephemeris Solar Thermal Washout Pedal."""
    return Pedal(
        name="thermal_washout",
        doc="Calculates solar elevation and modulates LPF and reverb decay into dawn.",
        knobs=(
            Knob("solar_elevation", kind="float", lo=-20.0, hi=10.0, default=-8.0, unit="deg", doc="Sun depression/elevation angle"),
            Knob("thermal_radiance", kind="float", lo=0.0, hi=1000.0, default=0.0, unit="lux", doc="Solar thermal lux radiance"),
            Knob("washout_active", kind="bool", default=False, doc="Engage thermal dawn filter plunge"),
        ),
        binding=PhraseBinding(template="washout:elev={solar_elevation}deg,lux={thermal_radiance},active={washout_active}", dialect="dsp"),
    )


def make_transient_pedal() -> Pedal:
    """Creates the Dual-Threshold Transient Shaping Compressor Pedal.

    Two thresholds, not one, because peak detection and baseline detection are
    different jobs: ``peak_threshold_db`` catches the transient itself, while
    ``baseline_threshold_db`` is the stable floor the signal settles to. The
    compressor works the band between them -- ``depth_db`` is how far into that
    band it pulls, so depth is bounded by the gap the two thresholds define
    rather than by an absolute gain figure.
    """
    return Pedal(
        name="transient_compressor",
        doc="Dual-threshold transient shaper: peak capture, baseline floor, depth-pass compression.",
        knobs=(
            Knob("peak_threshold_db", kind="float", lo=-60.0, hi=0.0, default=-6.0, unit="dB", doc="Upper threshold -- transient peak capture point"),
            Knob("baseline_threshold_db", kind="float", lo=-90.0, hi=-6.0, default=-24.0, unit="dB", doc="Lower threshold -- stable baseline floor"),
            Knob("depth_db", kind="float", lo=0.0, hi=48.0, default=6.0, unit="dB", doc="Compression depth travelled into the peak/baseline band"),
            Knob("ratio", kind="float", lo=1.0, hi=20.0, default=4.0, unit=":1", doc="Compression ratio above the peak threshold"),
            Knob("attack_ms", kind="float", lo=0.1, hi=200.0, default=8.0, unit="ms", doc="Transient attack time"),
            Knob("release_ms", kind="float", lo=5.0, hi=2000.0, default=120.0, unit="ms", doc="Release back to baseline"),
            Knob("knee_db", kind="float", lo=0.0, hi=24.0, default=6.0, unit="dB", doc="Soft-knee width around the peak threshold"),
        ),
        binding=PhraseBinding(
            template="comp:peak={peak_threshold_db}dB,base={baseline_threshold_db}dB,depth={depth_db}dB,ratio={ratio},atk={attack_ms}ms,rel={release_ms}ms",
            dialect="dsp",
        ),
        # Pedal.__init__ no longer takes mutates (docs/consent-hierarchy-audit-
        # 2026-08-25.md, Bypass A) -- PhraseBinding is inherently non-mutating,
        # so the verdict is unchanged.
    )


def make_limiter_pedal() -> Pedal:
    """Creates the Parallel Ceiling Limiter Pedal.

    Sits parallel to the compressor rather than after it -- ``blend`` is the
    parallel mix, so at 0.0 the limiter contributes nothing and the compressor's
    output passes untouched. ``cutoff_hz`` is the chain-in from the filter
    stage: only content below it is fed to the limiter, so the trim acts on the
    band that actually clips instead of the whole signal.
    """
    return Pedal(
        name="parallel_limiter",
        doc="Parallel-path ceiling limiter trimming clipped peaks, fed by a filter cutoff.",
        knobs=(
            Knob("ceiling_db", kind="float", lo=-24.0, hi=0.0, default=-0.3, unit="dB", doc="Hard ceiling -- nothing passes above this"),
            Knob("cutoff_hz", kind="float", lo=20.0, hi=20000.0, default=20000.0, unit="Hz", doc="Chain-in cutoff; only content below is limited"),
            Knob("blend", kind="float", lo=0.0, hi=1.0, default=0.0, unit="ratio", doc="Parallel mix -- 0.0 bypasses the limiter path entirely"),
            Knob("lookahead_ms", kind="float", lo=0.0, hi=20.0, default=1.5, unit="ms", doc="Lookahead for clip prediction"),
            Knob("trim_db", kind="float", lo=-12.0, hi=12.0, default=0.0, unit="dB", doc="Make-up trim after limiting"),
        ),
        binding=PhraseBinding(
            template="limiter:ceil={ceiling_db}dB,cut={cutoff_hz}Hz,blend={blend},look={lookahead_ms}ms,trim={trim_db}dB",
            dialect="dsp",
        ),
    )


def build_automation_rack() -> Rack:
    """Assembles a full DSP and automation rack holding all embedded pedals."""
    rack = Rack()
    rack.add(make_spatial_pedal())
    rack.add(make_crossover_pedal())
    rack.add(make_filter_pedal())
    rack.add(make_reverb_pedal())
    rack.add(make_delay_pedal())
    rack.add(make_thermal_washout_pedal())
    rack.add(make_transient_pedal())
    rack.add(make_limiter_pedal())
    return rack


# ==============================================================================
# Preset Board Builders
# ==============================================================================

def build_sunrise_washout_board(steps: int = 8) -> Board:
    """Builds an autonomous Sunrise Thermal Washout board."""
    chain = f"thermal_washout:solar_elevation=-2.5~0.0@{steps},washout_active=true/series_filter:lpf_cutoff=20000^800@{steps},hpf_cutoff=20"
    return Board.from_chain("sunrise-washout", chain, doc="Sunrise Thermal Washout sweep")


def build_spatial_expansion_board(
    steps: int | None = None,
    *,
    radius_steps: int = 8,
    width_steps: int = 8,
    high_width_steps: int = 4,
) -> Board:
    """Builds a Macro Horizon Spatial Expansion board with Sub-Anchor.

    Called with no arguments this matches the ``spatial-expansion`` entry in
    ``boards/automation.toml`` exactly: 8 x 8 x 4 = 256 frames, right on
    ``DEFAULT_MAX_FRAMES``. ``high_width`` carries the narrower sweep because
    something had to give and the sub-anchor is the least interesting axis.

    ``steps`` is the original uniform override and still applies to every axis,
    so existing callers keep their behaviour — but note that a uniform 8 gives
    512 frames and ``resolve`` will refuse it, which is correct.
    """
    if steps is not None:
        radius_steps = width_steps = high_width_steps = steps
    chain = (
        f"spatial:radius=25^8000@{radius_steps},stereo_width=1.0~2.5@{width_steps}"
        f"/crossover:split_freq=120,low_width=1.0,high_width=1.0~2.5@{high_width_steps}"
    )
    return Board.from_chain("spatial-expansion", chain, doc="Spatial expansion with sub-anchor")


def build_massano_transition_board(
    steps: int | None = None,
    *,
    wet_steps: int = 2,
    decay_steps: int = 8,
    feedback_steps: int = 8,
) -> Board:
    """Builds a Granular Transition into Melodic Techno board.

    Called with no arguments this matches the ``massano-transition`` entry in
    ``boards/automation.toml``: 2 x 8 x 2 x 8 = 256 frames. ``decay`` and
    ``feedback`` keep full resolution because they are the two the transition is
    actually about; both ``wet_dry`` axes are collapsed to endpoints.

    ``steps`` is the original uniform override and still applies to every axis.
    A uniform 8 gives 4096 frames, which ``resolve`` will refuse.
    """
    if steps is not None:
        wet_steps = decay_steps = feedback_steps = steps
    chain = (
        f"reverb_shimmer:wet_dry=0.1~0.7@{wet_steps},decay=1.4^5.2@{decay_steps}"
        f"/ping_pong_delay:wet_dry=0.04~0.6@{wet_steps},feedback=0.3~0.78@{feedback_steps}"
    )
    return Board.from_chain("massano-transition", chain, doc="Granular transition into Massano")


def build_strobe_isolation_board(steps: int = 5) -> Board:
    """Builds a Series Surgical Isolation Filter board for Strobe."""
    chain = f"series_filter:hpf_cutoff=20^250@{steps},lpf_cutoff=20000^3500@{steps},bandpass_active=true"
    return Board.from_chain("strobe-isolation", chain, doc="Series surgical isolation filter")


# ==============================================================================
# Master High-Level Automation API
# ==============================================================================

@dataclass(frozen=True, slots=True)
class AutomationFrame:
    index: int
    bar: float
    beat: float
    reverb_wet: float
    reverb_decay_s: float
    delay_wet: float
    delay_feedback: float
    hpf_cutoff_hz: float
    lpf_cutoff_hz: float
    crossfader: float
    ducking_db: float = 0.0
    annotation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "bar": self.bar,
            "beat": self.beat,
            "reverb_wet": self.reverb_wet,
            "reverb_decay_s": self.reverb_decay_s,
            "delay_wet": self.delay_wet,
            "delay_feedback": self.delay_feedback,
            "hpf_cutoff_hz": self.hpf_cutoff_hz,
            "lpf_cutoff_hz": self.lpf_cutoff_hz,
            "crossfader": self.crossfader,
            "ducking_db": self.ducking_db,
            "annotation": self.annotation,
        }


class AutomationController:
    """Native xobpm Automation Engine bridging DSP pedals to live event cycles."""

    def __init__(self, rack: Rack | None = None):
        self.rack = rack or build_automation_rack()

    def resolve_board(self, board: Board) -> list[Frame]:
        """Resolves any Board instance using the automation rack."""
        return board.resolve(self.rack)

    def emit_plan(self, board: Board) -> str:
        """Renders the execution plan for a board."""
        frames = self.resolve_board(board)
        return emit_plan(board, self.rack, frames)

    def run_board(self, board: Board, timeout: int = 30) -> list[FrameResult]:
        """Executes read-only automation frames on the board."""
        frames = self.resolve_board(board)
        return run_frames(board, self.rack, frames, timeout=timeout)

    # -------------------------------------------------------------------------
    # Custom callables — registering functions onto the executable surface
    # -------------------------------------------------------------------------

    def register(
        self,
        name: str,
        target: Any,
        *,
        knobs: tuple[Knob, ...] | list[Knob] = (),
        doc: str = "",
        mutates: bool | None = None,
    ) -> Pedal:
        """Register a callable as a pedal on this rack.

        ``target`` is either a ``"module:callable"`` string or a module-level
        callable, which is verified to round-trip before the pedal is built.
        Once registered the pedal is addressable from the chain DSL like any
        other, which is what makes it usable inside a governed pipeline.

        ``mutates`` is not inferred. Omit it and the pedal mutates, so any frame
        containing it defers — see :mod:`xobpm.callables`.

        Raises:
            FxError: the target cannot be addressed.
            PedalError: the rack already holds a pedal of this name.
        """
        pedal = fx_pedal(name, target, knobs=knobs, doc=doc, mutates=mutates)
        self.rack.add(pedal)
        return pedal

    def executable(self) -> list[dict[str, Any]]:
        """The executable list: which pedals would run, and why the rest would not."""
        return executable_report(self.rack)

    def plan_call(self, name: str, **values: Any) -> dict[str, Any]:
        """Render one registered pedal's call descriptor without performing it.

        The inspect-before-you-run counterpart to :meth:`run_board`. Values are
        coerced through the pedal's knobs, so a range violation surfaces here
        rather than inside the callable.
        """
        pedal = self.rack.get(name)
        from .binding import PythonBinding
        if pedal.binding is None or pedal.binding.kind != "python":
            raise FxError(f"pedal {name!r} is not a python-bound callable")
        binding = cast(PythonBinding, pedal.binding)
        coerced = pedal.coerce({**{k.name: k.default for k in pedal.knobs
                                   if k.default is not None}, **values})
        return {
            "pedal": pedal.name,
            "executable": not pedal.effective_mutates,
            **binding.render(coerced),
        }

    def generate_thermal_washout_board(
        self,
        start_elevation: float = -2.5,
        end_elevation: float = 0.2,
        steps: int = 32
    ) -> list[dict[str, Any]]:
        """Generates the parameter sequence for the Sunrise Thermal Washout protocol."""
        results: list[dict[str, Any]] = []
        for i in range(steps):
            t = i / (steps - 1)
            elev = start_elevation + (end_elevation - start_elevation) * t

            if elev < -2.0:
                lpf = 20000.0
                decay = 1.2
            else:
                progress = max(0.0, min(1.0, (elev + 2.0) / 2.0))
                lpf = 20000.0 - (19200.0 * (progress ** 2))
                decay = 1.2 + (6.8 * (1.0 / (1.0 + math.exp(-8 * (progress - 0.5)))))

            results.append({
                "step": i + 1,
                "solar_elevation_deg": round(elev, 3),
                "lpf_cutoff_hz": round(lpf, 1),
                "reverb_decay_s": round(decay, 2),
                "sub_anchor_width": 1.0,
                "high_band_width": round(1.0 + 1.5 * (t ** 1.3), 3),
            })
        return results

    def generate_sub_beat_transition(
        self,
        total_bars: int = 32,
        steps_per_bar: int = 16,
        target_bpm: float = 126.0
    ) -> list[AutomationFrame]:
        """Generates 512-step sub-beat granular transition."""
        total_steps = total_bars * steps_per_bar
        frames: list[AutomationFrame] = []
        for step in range(total_steps):
            bar = (step // steps_per_bar) + 1
            beat = ((step % steps_per_bar) / (steps_per_bar / 4)) + 1
            t = step / total_steps

            annotation = ""
            if bar <= 16:
                rev_wet = 0.10 + 0.08 * math.sin(t * math.pi * 4)
                rev_decay = 1.4
                del_wet = 0.12 if beat > 3.5 else 0.04
                del_fb = 0.30
                hpf = 20.0
                lpf = 20000.0
                xfade = 0.15 * (bar / 16.0)
                if bar == 1 and beat == 1.0:
                    annotation = "CUE INTRO"
            elif 16 < bar <= 31:
                wash_t = (bar - 16) / 15.0
                rev_wet = 0.18 + 0.50 * (wash_t ** 2.2)
                rev_decay = 1.4 + 3.8 * wash_t
                del_wet = 0.15 + 0.45 * wash_t
                del_fb = 0.30 + 0.48 * (wash_t ** 1.5)
                hpf = 20.0 + 830.0 * (wash_t ** 2.0)
                lpf = 20000.0
                xfade = 0.15 + 0.70 * (1.0 / (1.0 + math.exp(-6 * (wash_t - 0.5))))
                if bar == 17 and beat == 1.0:
                    annotation = "BEGIN WASHOUT BLOOM"
            else:
                rev_wet = 0.06
                rev_decay = 1.2
                del_wet = 0.0
                del_fb = 0.0
                hpf = 20.0
                lpf = 20000.0
                xfade = 1.0
                if bar == 32 and beat == 1.0:
                    annotation = "★ DROP DOWNBEAT: SNAP DRY"

            frames.append(
                AutomationFrame(
                    index=step,
                    bar=float(bar),
                    beat=round(beat, 2),
                    reverb_wet=round(rev_wet, 3),
                    reverb_decay_s=round(rev_decay, 2),
                    delay_wet=round(del_wet, 3),
                    delay_feedback=round(del_fb, 3),
                    hpf_cutoff_hz=round(hpf, 1),
                    lpf_cutoff_hz=round(lpf, 1),
                    crossfader=round(xfade, 3),
                    annotation=annotation,
                )
            )
        return frames


def fx(rack: Rack | None = None) -> AutomationController:
    """Standard entrypoint for xobpm automation: ``from xobpm import fx``.

    Returns a controller over the six built-in DSP pedals, or over ``rack`` if
    one is supplied — pass a harvested rack to drive galvastron, mangrove or
    tron-health through the same surface.

    Custom callables join it by registration::

        ctrl = fx()
        ctrl.register("summarise", my_module.summarise,
                      knobs=(Knob("limit", kind="int", lo=1, hi=100, default=10),),
                      mutates=False)
        ctrl.executable()          # what would actually run
        ctrl.plan_call("summarise", limit=25)   # inspect the call, run nothing
        ctrl.run_board(Board.from_chain("b", "summarise:limit=25"))
    """
    return AutomationController(rack)
