"""
Test suite for xobpm Modular Live Session, Space Creation, and Safe Rerouting
=============================================================================
"""

from xobpm import (
    CircuitState,
    build_automation_rack,
    create_live_session,
    parse_chain,
)
from xobpm.board import Board


class TestLiveSessionAutomation:
    """Validates modular session parameters, health decay policies, and circuit routing."""

    def test_live_session_initial_state(self) -> None:
        session = create_live_session("test-session-alpha")
        assert session.session_id == "test-session-alpha"
        assert session.health.health == 1.0
        assert session.health.trust == 1.0
        assert session.routing.circuit_state == CircuitState.CLOSED
        assert session.routing.active_route == session.routing.primary_route
        assert session.dsp.reverb_wet == 0.15
        assert session.routing.current_backoff_delay_s == 0.0

    def test_moderate_health_loss_creates_space_and_backoff(self) -> None:
        session = create_live_session("test-session-degraded")
        rack = build_automation_rack()

        # Simulate health & trust drop to 0.50 (stress = 0.50)
        session.modulate_health(delta_health=-0.50, delta_trust=-0.50, reason="NETWORK_CONGESTION")

        assert session.health.health == 0.50
        assert session.health.trust == 0.50
        assert session.routing.circuit_state == CircuitState.HALF_OPEN

        # Verify Exponential Backoff & Rate Throttling
        assert session.routing.current_backoff_delay_s > 0.10
        assert session.routing.current_rate_limit_rps < 1000.0

        # Verify "Create Space" Acoustic Reverb & Filter Swells
        assert session.dsp.reverb_wet > 0.40       # Reverb wet swells
        assert session.dsp.reverb_decay > 6.0      # Reverb tail lengthens
        assert session.dsp.lpf_cutoff < 10000.0    # LPF cuts down to soften stream
        assert session.dsp.ducking_db < -12.0      # Deeper delay ducking
        assert session.dsp.radius > 5000.0         # Spatial radius widens

        # Verify emitted DSL binds to rack
        dsl = session.dsp.to_chain_dsl()
        board = Board.from_chain("degraded_chain", dsl)
        frames = board.resolve(rack)
        assert len(frames) == 1

    def test_critical_health_loss_trips_circuit_and_safe_reroutes(self) -> None:
        session = create_live_session("test-session-critical")
        rack = build_automation_rack()

        # Drop health & trust to 0.10 (stress = 0.90)
        session.modulate_health(delta_health=-0.90, delta_trust=-0.90, reason="PACKET_LOSS_CRITICAL")

        assert session.health.health == 0.10
        assert session.health.trust == 0.10
        assert session.routing.circuit_state == CircuitState.OPEN
        assert session.routing.active_route == session.routing.fallback_route
        assert session.routing.crossfader == 1.0
        assert session.dsp.washout_active is True

        # Verify emitted DSL is valid and executable
        dsl = session.dsp.to_chain_dsl()
        board = Board.from_chain("critical_chain", dsl)
        frames = board.resolve(rack)
        assert len(frames) == 1
        assert frames[0].values["thermal_washout"]["washout_active"] is True

    def test_recovery_pulse_restores_primary_route(self) -> None:
        session = create_live_session("test-session-recovery")
        session.modulate_health(delta_health=-0.90, delta_trust=-0.90)
        assert session.routing.circuit_state == CircuitState.OPEN

        # Recover session
        session.recover_session(step_boost=0.95)
        assert session.health.health >= 0.95
        assert session.health.trust >= 0.95
        assert session.routing.circuit_state == CircuitState.CLOSED
        assert session.routing.active_route == session.routing.primary_route
        assert session.routing.crossfader == 0.0
        assert session.dsp.reverb_wet <= 0.20

    def test_rate_limit_and_backoff_boundary_clamps(self) -> None:
        """Rate limit must not drop below min_rate_limit_rps and backoff must not exceed max_backoff_s."""
        session = create_live_session("test-session-boundary")
        # Extreme negative drop
        session.modulate_health(delta_health=-5.0, delta_trust=-5.0)
        assert session.routing.current_rate_limit_rps == session.routing.min_rate_limit_rps
        assert session.routing.current_backoff_delay_s == session.routing.max_backoff_s

    def test_consecutive_errors_tracking(self) -> None:
        """Error counter must increment on failure and decrement on recovery."""
        session = create_live_session("test-session-errors")
        assert session.health.consecutive_errors == 0

        session.modulate_health(delta_health=-0.1, delta_trust=-0.1)
        assert session.health.consecutive_errors == 1

        session.modulate_health(delta_health=-0.1, delta_trust=-0.1)
        assert session.health.consecutive_errors == 2

        session.modulate_health(delta_health=0.2, delta_trust=0.2)
        assert session.health.consecutive_errors == 1

    def test_custom_fallback_route_configuration(self) -> None:
        """Custom primary and fallback nodes must be respected by dynamic circuit."""
        session = create_live_session("test-session-custom-route")
        session.routing.primary_route = "node://custom-primary-01"
        session.routing.fallback_route = "node://custom-failover-99"
        session.routing.active_route = "node://custom-primary-01"

        # Trip circuit
        session.modulate_health(delta_health=-0.80, delta_trust=-0.80)
        assert session.routing.active_route == "node://custom-failover-99"
        assert session.routing.circuit_state == CircuitState.OPEN

    def test_chain_dsl_round_trip_and_pedal_structure(self) -> None:
        """The DSP chain DSL emitted at any stress level must parse into 6 distinct pedal steps."""
        session = create_live_session("test-session-dsl")
        rack = build_automation_rack()

        for health_val in (1.0, 0.75, 0.50, 0.25, 0.0):
            session.health.health = health_val
            session.health.trust = health_val
            session._apply_dynamic_space_creation_policy("STEP_PROBE")
            dsl = session.dsp.to_chain_dsl()
            steps = parse_chain(dsl)
            assert len(steps) == 6
            board = Board.from_chain("dsl_step", dsl)
            frames = board.resolve(rack)
            assert len(frames) == 1
