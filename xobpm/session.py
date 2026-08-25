"""xobpm.session — Modular Live Session Parameters & Dynamic Routing Automation.

This module formalises live session telemetry into modular parameter groups:
* :class:`AudioDSPParams`: 6-pedal audio processing parameters (reverb, filter, spatial, etc.)
* :class:`SessionHealthParams`: Dynamic health, trust, jitter, and error metrics
* :class:`NetworkRoutingParams`: Dynamic rate limits, exponential backoff, circuit state, and routes
* :class:`LiveSession`: High-level session controller executing dynamic parameter modulation
  policies (such as "creating space" via reverb bloom and exponential backoff during health drops).
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class CircuitState(StrEnum):
    CLOSED = "CLOSED"          # Healthy, direct primary route
    HALF_OPEN = "HALF_OPEN"    # Probing / recovering
    OPEN = "OPEN"              # Degraded / routed to safe fallback


@dataclass
class AudioDSPParams:
    """Acoustic and spatial DSP parameters matching xobpm pedal interfaces."""

    # Spatial
    radius: float = 2500.0
    sensitivity: float = 0.85
    stereo_width: float = 1.85
    decay_lambda: float = 0.04

    # Crossover
    split_freq: float = 120.0
    low_width: float = 1.0
    high_width: float = 1.75

    # Series Filter
    hpf_cutoff: float = 20.0
    lpf_cutoff: float = 18500.0
    resonance_q: float = 0.707
    bandpass_active: bool = False

    # Reverb Shimmer
    reverb_wet: float = 0.15
    reverb_decay: float = 2.4
    reverb_shimmer: float = 0.20
    reverb_damping: float = 0.40

    # Ping-Pong Delay
    delay_wet: float = 0.10
    delay_feedback: float = 0.35
    delay_high_pass: float = 300.0
    ducking_db: float = -6.0

    # Thermal Washout
    solar_elevation: float = 0.0
    thermal_radiance: float = 0.50
    washout_active: bool = False

    def to_chain_dsl(self) -> str:
        """Emits standard xobpm chain DSL string."""
        steps = [
            f"spatial:radius={round(self.radius, 1)},stereo_width={round(self.stereo_width, 2)}",
            f"crossover:split_freq={round(self.split_freq, 1)},high_width={round(self.high_width, 2)}",
            f"series_filter:hpf_cutoff={round(self.hpf_cutoff, 1)},lpf_cutoff={round(self.lpf_cutoff, 1)}",
            f"reverb_shimmer:wet_dry={round(self.reverb_wet, 3)},decay={round(self.reverb_decay, 2)},shimmer={round(self.reverb_shimmer, 2)}",
            f"ping_pong_delay:wet_dry={round(self.delay_wet, 3)},ducking_db={round(self.ducking_db, 1)}",
            f"thermal_washout:solar_elevation={round(self.solar_elevation, 2)},washout_active={str(self.washout_active).lower()}",
        ]
        return "/".join(steps)


@dataclass
class SessionHealthParams:
    """Dynamic session integrity, latency, and operational trust metrics."""

    health: float = 1.0          # Normalized 0.0 (dead) to 1.0 (pristine)
    trust: float = 1.0           # Operational trust score 0.0 (untrusted) to 1.0 (verified)
    latency_ms: float = 18.5     # Real-time round-trip latency
    jitter_ms: float = 1.2       # Latency variance
    packet_loss_pct: float = 0.0 # Packet loss percentage
    consecutive_errors: int = 0  # Count of continuous error events
    last_heartbeat: float = field(default_factory=time.time)

    @property
    def is_degraded(self) -> bool:
        return self.health < 0.70 or self.trust < 0.70

    @property
    def is_critical(self) -> bool:
        return self.health < 0.30 or self.trust < 0.30


@dataclass
class NetworkRoutingParams:
    """Transport rate limits, backoff exponents, and circuit routing configuration."""

    base_rate_limit_rps: float = 1000.0
    current_rate_limit_rps: float = 1000.0
    min_rate_limit_rps: float = 10.0

    base_backoff_s: float = 0.05
    backoff_multiplier: float = 2.0
    backoff_exponent: float = 2.5
    current_backoff_delay_s: float = 0.0
    max_backoff_s: float = 8.0

    primary_route: str = "node://edge-audio-ingress-01"
    fallback_route: str = "node://safe-standby-buffer-09"
    active_route: str = "node://edge-audio-ingress-01"
    circuit_state: CircuitState = CircuitState.CLOSED
    crossfader: float = 0.0  # 0.0 = 100% Primary, 1.0 = 100% Fallback


@dataclass
class LiveSession:
    """Master controller modularizing session parameters and driving dynamic policies."""

    session_id: str
    dsp: AudioDSPParams = field(default_factory=AudioDSPParams)
    health: SessionHealthParams = field(default_factory=SessionHealthParams)
    routing: NetworkRoutingParams = field(default_factory=NetworkRoutingParams)
    history_events: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    # Keep unbounded growth from leaking long-running `serve`
    HISTORY_MAX: int = 500

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        # Lock is not picklable — recreate on unpickle
        state["_lock"] = None
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        state["_lock"] = threading.Lock()
        self.__dict__.update(state)

    def __deepcopy__(self, memo: dict[int, Any]) -> LiveSession:
        import copy

        # Copy without lock, then assign fresh lock
        state = copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "_lock"}, memo)
        obj = LiveSession.__new__(LiveSession)
        obj.__dict__.update(state)
        obj._lock = threading.Lock()
        return obj

    def modulate_health(self, delta_health: float, delta_trust: float, reason: str = "") -> dict[str, Any]:
        """Modulates session health/trust and executes 'Create Space' & safe-routing automation."""
        with self._lock:
            # Clamp metrics
            self.health.health = round(max(0.0, min(1.0, self.health.health + delta_health)), 4)
            self.health.trust = round(max(0.0, min(1.0, self.health.trust + delta_trust)), 4)
            self.health.last_heartbeat = time.time()

            if delta_health < 0 or delta_trust < 0:
                self.health.consecutive_errors += 1
            else:
                self.health.consecutive_errors = max(0, self.health.consecutive_errors - 1)

            # Trigger dynamic automation (expects lock held; mutates routing/dsp/history)
            return self._apply_dynamic_space_creation_policy_locked(reason)

    def _apply_dynamic_space_creation_policy(self, reason: str = "") -> dict[str, Any]:
        """Public wrapper — acquires lock then delegates to locked implementation."""
        with self._lock:
            return self._apply_dynamic_space_creation_policy_locked(reason)

    def _apply_dynamic_space_creation_policy_locked(self, reason: str = "") -> dict[str, Any]:
        """Dynamic policy: When losing health/trust, embed the reverb chain into rate-limit

        and exponential backoff parameters to 'create space' then safely route the session.
        """
        trust = self.health.trust
        health = self.health.health
        stress = 1.0 - min(trust, health)  # 0.0 (healthy) -> 1.0 (critically degraded)

        # 1. Exponential Backoff & Dynamic Rate Limit Modulation
        if stress > 0.05:
            # Backoff delay expands exponentially with stress up to max_backoff_s with multiplier scaling
            backoff_delay = self.routing.base_backoff_s * math.pow(
                self.routing.max_backoff_s / self.routing.base_backoff_s,
                math.pow(stress, self.routing.backoff_exponent / 2.0),
            )
            self.routing.current_backoff_delay_s = min(self.routing.max_backoff_s, round(backoff_delay, 4))

            # Rate limit contracts dynamically with exponent dampening
            rps_factor = max(0.0, math.pow(1.0 - stress, self.routing.backoff_exponent))
            self.routing.current_rate_limit_rps = max(
                self.routing.min_rate_limit_rps,
                round(self.routing.base_rate_limit_rps * rps_factor, 1)
            )
        else:
            self.routing.current_backoff_delay_s = 0.0
            self.routing.current_rate_limit_rps = self.routing.base_rate_limit_rps

        # 2. 'Create Space' Reverb & Acoustic Envelope Modulation
        # As session degrades, bloom reverb and decay to diffuse transient congestion
        # and low-pass filter the harsh stream to give headroom while backing off.
        self.dsp.reverb_wet = min(0.92, round(0.15 + 0.75 * (stress ** 1.5), 3))
        self.dsp.reverb_decay = min(12.0, round(2.4 + 9.6 * stress, 2))
        self.dsp.reverb_shimmer = min(1.0, round(0.20 + 0.70 * stress, 2))

        # Series Filter: Low-pass sweep down to soften signal (Logarithmic / Exp glide)
        self.dsp.lpf_cutoff = max(650.0, round(18500.0 * math.exp(-2.8 * stress), 1))

        # Ping-Pong Delay & Ducking: Deepen ducking so transients don't smear during backoff
        self.dsp.ducking_db = round(-6.0 - (stress * 18.0), 1)
        self.dsp.delay_wet = min(0.65, round(0.10 + 0.45 * stress, 3))

        # Spatial Radius: Expand acoustic horizon to symbolize buffering buffer space (extended 15km)
        self.dsp.radius = min(15000.0, round(2500.0 * (1.0 + 3.0 * stress), 1))
        self.dsp.stereo_width = min(2.8, round(1.85 + 0.80 * stress, 2))

        # 3. Safe Route Transition / Circuit Breaker
        # Hard-trip rule: If consecutive errors >= 3, force open
        force_trip = self.health.consecutive_errors >= 3

        # Network penalty adjustment: Packet loss & Jitter increase stress
        net_penalty = (self.health.packet_loss_pct / 10.0) * 0.2 + max(0.0, (self.health.jitter_ms - 5.0) / 20.0) * 0.1
        stress = min(1.0, stress + net_penalty)

        if stress >= 0.70 or force_trip:
            # Critical degradation or consecutive failures: Trip circuit to OPEN
            self.routing.circuit_state = CircuitState.OPEN
            self.routing.active_route = self.routing.fallback_route
            self.routing.crossfader = 1.0
            self.dsp.washout_active = True
            action = "CIRCUIT_TRIPPED_SAFE_REROUTE"
            if force_trip:
                action += "_CONSECUTIVE_ERRORS"
        elif stress >= 0.35:
            # Warning degradation: HALF_OPEN, start proportional crossfade to fallback
            self.routing.circuit_state = CircuitState.HALF_OPEN
            self.routing.crossfader = round((stress - 0.35) / 0.35, 2)
            self.routing.active_route = f"{self.routing.primary_route}?probe=true"
            action = "CREATING_SPACE_BACKOFF_ACTIVE"
        else:
            # Healthy: CLOSED, direct primary route
            self.routing.circuit_state = CircuitState.CLOSED
            self.routing.active_route = self.routing.primary_route
            self.routing.crossfader = 0.0
            self.dsp.washout_active = False
            action = "HEALTHY_STEADY_STATE"

        event = {
            "timestamp": time.time(),
            "action": action,
            "reason": reason,
            "stress": round(stress, 3),
            "health": round(self.health.health, 3),
            "trust": round(self.health.trust, 3),
            "backoff_delay_s": self.routing.current_backoff_delay_s,
            "rate_limit_rps": self.routing.current_rate_limit_rps,
            "reverb_wet": self.dsp.reverb_wet,
            "reverb_decay_s": self.dsp.reverb_decay,
            "lpf_cutoff_hz": self.dsp.lpf_cutoff,
            "active_route": self.routing.active_route,
            "circuit_state": self.routing.circuit_state.value,
            "crossfader": self.routing.crossfader,
            "chain_dsl": self.dsp.to_chain_dsl(),
        }
        self.history_events.append(event)
        # Bound growth for long-running `serve`
        if len(self.history_events) > self.HISTORY_MAX:
            # keep most recent HISTORY_MAX entries
            self.history_events = self.history_events[-self.HISTORY_MAX :]
        return event

    def recover_session(self, step_boost: float = 0.25) -> dict[str, Any]:
        """Recovers session health/trust towards 1.0, restoring direct routing and tight DSP."""
        return self.modulate_health(delta_health=step_boost, delta_trust=step_boost, reason="RECOVERY_PULSE")

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-serializable dictionary representation of the session."""
        stress = 1.0 - min(self.health.health, self.health.trust)
        return {
            "session_id": self.session_id,
            "gauges": {
                "health": round(self.health.health, 3),
                "trust": round(self.health.trust, 3),
                "stress": round(stress, 3),
                "latency_ms": self.health.latency_ms,
                "consecutive_errors": self.health.consecutive_errors,
            },
            "routing": {
                "circuit_state": self.routing.circuit_state.value,
                "active_route": self.routing.active_route,
                "primary_route": self.routing.primary_route,
                "fallback_route": self.routing.fallback_route,
                "crossfader": self.routing.crossfader,
                "rate_limit_rps": self.routing.current_rate_limit_rps,
                "backoff_delay_s": self.routing.current_backoff_delay_s,
            },
            "dsp_space": {
                "reverb_wet": self.dsp.reverb_wet,
                "reverb_decay_s": self.dsp.reverb_decay,
                "reverb_shimmer": self.dsp.reverb_shimmer,
            },
            "history_events": self.history_events,
        }


def create_live_session(session_id: str = "live-master-01") -> LiveSession:
    """Factory helper to spin up an initial pristine LiveSession instance."""
    return LiveSession(session_id=session_id)
