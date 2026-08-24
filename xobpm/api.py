"""xobpm.api — Pure Python stdlib async/await REST API surface.

Minimal, simple, and dependency-free REST server built on stdlib `asyncio`.
Provides endpoints for:
* Health and liveness (`GET /api/health`)
* Rack and pedal specifications (`GET /api/rack`)
* LiveSession state & resource gauges (`GET /api/session`)
* Dynamic health decay & 'Create Space' space-creation (`POST /api/session/health`)
* Health recovery pulses (`POST /api/session/recover`)
* Chain DSL resolution & frame compilation (`POST /api/chain/resolve`)
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ._version import __version__
from .automation import build_automation_rack
from .board import Board, BoardError
from .chain import ChainError, expand_chain, parse_chain
from .datagraph import render_visual_datagraph, synthesize_metrics, transform_context_visualizer
from .emit import EmitError, emit
from .governance import PatternClassifier
from .guardrails import (
    GuardrailViolationError,
    redact_sensitive_content,
    validate_host,
    validate_metric_records,
    validate_payload_size,
)
from .knob import KnobError
from .patch import PatchError, load_rig
from .pedal import PedalError, Rack
from .placement import (
    DEFAULT_BPM,
    DEFAULT_DIVISION,
    DEFAULT_LEAD_BIAS,
    PlacementError,
    make_placement_pedal,
    place_event,
)
from .run import run_frames
from .session import LiveSession, create_live_session

logger = logging.getLogger("xobpm.api")


def build_studio_rack() -> Rack:
    """The automation rack plus the placement pedal, for the Studio surface only.

    Deliberately not folded into build_automation_rack(): that function's exact
    six-pedal shape is depended on by fx(), harvest_automation(), and pedal-count
    assertions in tests/test_automation.py. Board.resolve() only binds pedals a
    chain actually names (xobpm/board.py), so a chain that never mentions
    "placement" resolves identically whether or not this pedal is in the rack —
    adding it here cannot change any existing chain's frames.
    """
    rack = build_automation_rack()
    rack.add(make_placement_pedal())
    return rack

# The rig Studio's preset browser reads. Resolved relative to this file, not
# cwd, so `xobpm serve` works the same regardless of the directory it was
# launched from.
_AUTOMATION_RIG_TOML = Path(__file__).parent.parent / "boards" / "automation.toml"

# xobpm/studio/ — the interactive knob surface served alongside the JSON API.
# Kept as a real directory read at request time (not importlib.resources):
# this package always ships as an unpacked wheel, never a zipapp, so a plain
# Path is simpler and lets _serve_static stay synchronous and easy to test.
_STUDIO_ROOT = (Path(__file__).parent / "studio").resolve()
_STATIC_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


@dataclass
class HttpRequest:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        if not self.body:
            return {}
        try:
            return json.loads(self.body.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"invalid JSON payload: {exc}") from exc


@dataclass
class HttpResponse:
    status: int = 200
    headers: dict[str, str] | None = None
    body: bytes = b""

    @classmethod
    def json(cls, data: Any, status: int = 200) -> HttpResponse:
        payload = json.dumps(data, indent=2, default=str).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(payload)),
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Server": f"xobpm-api/{__version__}",
        }
        return cls(status=status, headers=headers, body=payload)

    @classmethod
    def text(cls, text: str, status: int = 200) -> HttpResponse:
        payload = text.encode("utf-8")
        headers = {
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Length": str(len(payload)),
            "Access-Control-Allow-Origin": "*",
            "Server": f"xobpm-api/{__version__}",
        }
        return cls(status=status, headers=headers, body=payload)

    @classmethod
    def raw(cls, body: bytes, content_type: str, status: int = 200) -> HttpResponse:
        """A response with an explicit content-type, for static studio assets."""
        headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Server": f"xobpm-api/{__version__}",
        }
        return cls(status=status, headers=headers, body=body)


class _BadRequest(ValueError):
    """A malformed request body value, carrying the message the client should see.

    Raised by :func:`_int_param`, :func:`_float_param`, :func:`_object_body` and
    :func:`_chain_param` so malformed input becomes a clean 400 rather than
    escaping to the dispatcher's blanket handler as a 500 with a traceback — the
    same "every user-triggerable error becomes a clean message" rule the
    emit/run handlers already follow for chain errors.

    Call these helpers INSIDE the handler's try, never above it. Coercion above
    the guard is this package's recurring defect ("a guard placed one line too
    high"); widening an except tuple does not fix it, because the raise happens
    before the try is entered.
    """


def _int_param(body: dict[str, Any], name: str, default: int) -> int:
    """Read an integer parameter from a request body, refusing bad input cleanly."""
    raw = body.get(name, default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise _BadRequest(f"{name!r} must be an integer, got {raw!r}") from None


def _float_param(body: dict[str, Any], name: str, default: float) -> float:
    """Read a float parameter from a request body, refusing bad input cleanly.

    The float sibling of :func:`_int_param`. Bare ``float()`` calls sitting
    above (or without) a ``try`` were the same "guard one line too high" defect
    the int helper was written for.
    """
    raw = body.get(name, default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise _BadRequest(f"{name!r} must be a number, got {raw!r}") from None


def _object_body(request: HttpRequest) -> dict[str, Any]:
    """Parse a request body that must be a JSON object.

    Folds together the two ways a body reaches a handler malformed: bytes that
    are not JSON at all (``ValueError`` from :meth:`HttpRequest.json`), and
    valid JSON that is a list/string/number — which parses cleanly and then
    raises ``AttributeError`` on the first ``.get()``. Both become _BadRequest
    so the caller renders one clean 400.

    Not folded into ``HttpRequest.json()`` itself: handle_mcp_jsonrpc
    legitimately accepts a top-level array for JSON-RPC batch requests.
    """
    try:
        body = request.json()
    except ValueError as exc:
        raise _BadRequest(str(exc)) from None
    if not isinstance(body, dict):
        raise _BadRequest(f"request body must be a JSON object, got {type(body).__name__}")
    return body


def _chain_param(body: dict[str, Any]) -> str:
    """Read the required ``chain`` or ``chain_dsl`` parameter, refusing a non-string cleanly."""
    chain = body.get("chain") or body.get("chain_dsl")
    if not chain:
        raise _BadRequest("missing required 'chain' or 'chain_dsl' parameter in request body")
    if not isinstance(chain, str):
        raise _BadRequest(f"'chain' must be a string, got {type(chain).__name__}")
    return chain


class XobpmApiServer:
    """Async/await REST API server for xobpm parameter surfaces and telemetry."""

    def __init__(self, rack: Rack | None = None, session: LiveSession | None = None):
        from .apparat_bridge import ApparatWiringEngine
        from .governance import GovernanceLedger
        from .mcp_server import XobpmMcpServer

        self.rack = rack or build_studio_rack()
        self.session = session or create_live_session("live-master-01")
        self.ledger = GovernanceLedger()
        self.engine = ApparatWiringEngine(rack=self.rack, session=self.session, ledger=self.ledger)
        self.mcp = XobpmMcpServer(engine=self.engine)
        self.server: asyncio.Server | None = None
        self._routes: dict[tuple[str, str], Callable[[HttpRequest], Coroutine[Any, Any, HttpResponse]]] = {}
        self._register_routes()

    def _register_routes(self) -> None:
        self._routes[("GET", "/api/health")] = self.handle_health
        self._routes[("GET", "/health")] = self.handle_health
        self._routes[("GET", "/api/rack")] = self.handle_get_rack
        self._routes[("GET", "/api/session")] = self.handle_get_session
        self._routes[("GET", "/api/telemetry")] = self.handle_get_telemetry
        self._routes[("POST", "/api/session/health")] = self.handle_modulate_health
        self._routes[("POST", "/api/session/recover")] = self.handle_recover_session
        self._routes[("POST", "/api/chain/resolve")] = self.handle_resolve_chain
        self._routes[("POST", "/api/chain/emit")] = self.handle_emit_chain
        self._routes[("POST", "/api/chain/run")] = self.handle_run_chain
        self._routes[("GET", "/api/boards")] = self.handle_list_boards
        self._routes[("POST", "/api/chain/expand")] = self.handle_expand_chain
        self._routes[("POST", "/api/intent/resolve")] = self.handle_resolve_intent

        # Datagraph & Visualizer surface parity routes
        self._routes[("POST", "/api/datagraph/synthesize")] = self.handle_datagraph_synthesize
        self._routes[("POST", "/api/datagraph/visualize")] = self.handle_datagraph_visualize
        self._routes[("POST", "/api/context/visualizer")] = self.handle_context_visualizer

        # Governance & Apparat MCP Routes
        self._routes[("GET", "/api/compliance/policy")] = self.handle_compliance_policy
        self._routes[("GET", "/api/compliance/verify")] = self.handle_compliance_verify
        self._routes[("GET", "/api/compliance/documents")] = self.handle_compliance_documents
        self._routes[("GET", "/api/compliance/acknowledgement")] = (
            self.handle_compliance_acknowledgement
        )
        self._routes[("GET", "/api/governance/matrix")] = self.handle_governance_matrix
        self._routes[("POST", "/api/governance/check")] = self.handle_governance_check
        self._routes[("POST", "/api/governance/classify")] = self.handle_governance_classify
        self._routes[("POST", "/api/governance/pipeline")] = self.handle_governance_pipeline
        self._routes[("POST", "/api/governance/hitl")] = self.handle_governance_hitl
        self._routes[("POST", "/api/governance/rollback")] = self.handle_governance_rollback
        self._routes[("GET", "/api/mcp")] = self.handle_mcp_sse
        self._routes[("POST", "/api/mcp")] = self.handle_mcp_jsonrpc
        self._routes[("POST", "/api/mcp/messages")] = self.handle_mcp_jsonrpc
        self._routes[("GET", "/api/mcp/tools")] = self.handle_mcp_tools
        self._routes[("POST", "/api/mcp/call")] = self.handle_mcp_call
        self._routes[("GET", "/api/workflow")] = self.handle_get_workflow
        self._routes[("GET", "/api/workflow/inspect")] = self.handle_get_workflow
        self._routes[("POST", "/api/workflow/run")] = self.handle_run_workflow

    # -------------------------------------------------------------------------
    # Route Handlers
    # -------------------------------------------------------------------------

    async def handle_health(self, request: HttpRequest) -> HttpResponse:
        """Liveness check and system uptime gauge."""
        return HttpResponse.json({
            "status": "healthy",
            "service": "xobpm-api",
            "version": __version__,
            "timestamp": time.time(),
            "active_session": self.session.session_id,
        })

    async def handle_get_rack(self, request: HttpRequest) -> HttpResponse:
        """Inspect all available pedals and parameter knob ranges."""
        return HttpResponse.json({
            "pedals": [p.to_dict() for p in self.rack.pedals.values()],
            "count": len(self.rack.pedals),
        })

    async def handle_get_session(self, request: HttpRequest) -> HttpResponse:
        """Query real-time session gauges (health, trust, rate-limits, DSP space)."""
        stress = 1.0 - min(self.session.health.health, self.session.health.trust)
        return HttpResponse.json({
            "session_id": self.session.session_id,
            "gauges": {
                "health": round(self.session.health.health, 3),
                "trust": round(self.session.health.trust, 3),
                "stress": round(stress, 3),
                "latency_ms": self.session.health.latency_ms,
                "consecutive_errors": self.session.health.consecutive_errors,
            },
            "routing": {
                "circuit_state": self.session.routing.circuit_state.value,
                "active_route": self.session.routing.active_route,
                "primary_route": self.session.routing.primary_route,
                "fallback_route": self.session.routing.fallback_route,
                "crossfader": self.session.routing.crossfader,
                "rate_limit_rps": self.session.routing.current_rate_limit_rps,
                "backoff_delay_s": self.session.routing.current_backoff_delay_s,
            },
            "dsp_space": {
                "reverb_wet": self.session.dsp.reverb_wet,
                "reverb_decay_s": self.session.dsp.reverb_decay,
                "reverb_shimmer": self.session.dsp.reverb_shimmer,
                "lpf_cutoff_hz": self.session.dsp.lpf_cutoff,
                "hpf_cutoff_hz": self.session.dsp.hpf_cutoff,
                "spatial_radius_m": self.session.dsp.radius,
                "stereo_width": self.session.dsp.stereo_width,
                "ducking_db": self.session.dsp.ducking_db,
                "washout_active": self.session.dsp.washout_active,
            },
            "chain_dsl": self.session.dsp.to_chain_dsl(),
            "recent_events": self.session.history_events[-5:],
        })

    async def handle_modulate_health(self, request: HttpRequest) -> HttpResponse:
        """Modulates health/trust, triggering dynamic space creation and backoff."""
        try:
            body = _object_body(request)
            delta_health = _float_param(body, "delta_health", 0.0)
            delta_trust = _float_param(body, "delta_trust", 0.0)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        reason = str(body.get("reason", "API_REQUEST"))

        event = self.session.modulate_health(delta_health, delta_trust, reason=reason)
        return HttpResponse.json({
            "status": "success",
            "event": event,
            "current_session": {
                "health": self.session.health.health,
                "trust": self.session.health.trust,
                "circuit_state": self.session.routing.circuit_state.value,
                "active_route": self.session.routing.active_route,
                "backoff_delay_s": self.session.routing.current_backoff_delay_s,
                "rate_limit_rps": self.session.routing.current_rate_limit_rps,
                "chain_dsl": self.session.dsp.to_chain_dsl(),
                "dsp_space": {
                    "reverb_decay": self.session.dsp.reverb_decay,
                    "reverb_wet": self.session.dsp.reverb_wet,
                    "lpf_cutoff": self.session.dsp.lpf_cutoff,
                    "radius": self.session.dsp.radius,
                },
            }
        })

    async def handle_recover_session(self, request: HttpRequest) -> HttpResponse:
        """Recovers session health/trust towards pristine 1.0 steady state."""
        try:
            body = _object_body(request)
            boost = _float_param(body, "boost", 0.50)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        event = self.session.recover_session(step_boost=boost)
        return HttpResponse.json({
            "status": "recovered",
            "event": event,
            "session": {
                "health": self.session.health.health,
                "trust": self.session.health.trust,
                "circuit_state": self.session.routing.circuit_state.value,
                "active_route": self.session.routing.active_route,
                "chain_dsl": self.session.dsp.to_chain_dsl(),
            }
        })

    async def handle_resolve_chain(self, request: HttpRequest) -> HttpResponse:
        """Parses and resolves a chain DSL into concrete frames."""
        try:
            body = _object_body(request)
            chain_str = _chain_param(body)
            max_frames = _int_param(body, "max_frames", 256)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        try:
            board = Board.from_chain("api_board", chain_str, max_frames=max_frames)
            frames = board.resolve(self.rack)
            return HttpResponse.json({
                "chain": chain_str,
                "frame_count": len(frames),
                "frames": [f.to_dict() for f in frames],
            })
        except (ChainError, BoardError, PedalError, KnobError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_emit_chain(self, request: HttpRequest) -> HttpResponse:
        """Resolves a chain DSL and renders it through one of the emit targets.

        Target "placement" uses the `placement` pedal's knobs to compute the
        temporal position of each frame on a grid.
        """
        try:
            body = _object_body(request)
            chain_str = _chain_param(body)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        target = str(body.get("target", "phrase"))
        try:
            max_frames = _int_param(body, "max_frames", 256)
            board = Board.from_chain("studio_board", chain_str, max_frames=max_frames)
            frames = board.resolve(self.rack)

            if target == "placement":
                # Use the placement pedal's own knob defaults if the rack carries
                # one, else the placement module's defaults (a rack built without
                # the placement pedal, e.g. build_automation_rack()).
                p = self.rack.pedals.get("placement")
                if p is not None:
                    def_div = str(p.knob("division").default)
                    def_bpm = float(p.knob("bpm").default)
                    def_tail = float(p.knob("tail_s").default)
                    def_bias = float(p.knob("lead_bias").default)
                else:
                    def_div, def_bpm, def_tail, def_bias = DEFAULT_DIVISION, DEFAULT_BPM, 0.0, DEFAULT_LEAD_BIAS

                placements = []
                for f in frames:
                    pval = f.values.get("placement", {})
                    div = str(pval.get("division", def_div))
                    bpm = float(pval.get("bpm", def_bpm))
                    tail = float(pval.get("tail_s", def_tail))
                    bias = float(pval.get("lead_bias", def_bias))
                    placements.append(place_event(f.index, division=div, bpm=bpm, tail_s=tail, lead_bias=bias))

                return HttpResponse.json({
                    "chain": chain_str,
                    "target": target,
                    "frame_count": len(frames),
                    "output": [pl.to_dict() for pl in placements],
                })

            output = emit(target, board, self.rack, frames)
            return HttpResponse.json({
                "chain": chain_str,
                "target": target,
                "frame_count": len(frames),
                "output": output,
            })
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        except (ChainError, BoardError, EmitError, PedalError, KnobError, PlacementError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_run_chain(self, request: HttpRequest) -> HttpResponse:
        """Executes a chain if read-only; otherwise defers."""
        try:
            body = _object_body(request)
            chain_str = _chain_param(body)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        try:
            timeout = _int_param(body, "timeout", 120)
            max_frames = _int_param(body, "max_frames", 256)
            board = Board.from_chain("studio_board", chain_str, max_frames=max_frames)
            frames = board.resolve(self.rack)
            results = run_frames(board, self.rack, frames, timeout=timeout)
            return HttpResponse.json({
                "chain": chain_str,
                "results": [r.to_dict() for r in results],
            })
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        except (ChainError, BoardError, EmitError, PedalError, KnobError, PlacementError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_list_boards(self, request: HttpRequest) -> HttpResponse:
        """Lists the shipped automation presets (boards/automation.toml) for the
        studio surface's preset browser: name, doc, and the raw canonical chain.
        """
        try:
            rig = load_rig(_AUTOMATION_RIG_TOML)
        except PatchError as exc:
            return HttpResponse.json({"error": str(exc)}, status=500)

        return HttpResponse.json({
            "rig": rig.name,
            "boards": [
                {"name": board.name, "doc": board.doc, "chain": board.render_chain()}
                for board in rig.boards
            ],
        })

    async def handle_expand_chain(self, request: HttpRequest) -> HttpResponse:
        """Expands a chain (typically a preset's chain, which names only the knobs
        it sweeps) into a full per-pedal, per-knob token map against this server's
        rack — every knob named, the swept ones with their sweep token verbatim,
        everything else at its own default. See :func:`chain.expand_chain` for the
        derivation itself; the studio surface calls this route to populate every
        field when the operator loads a preset, so it edits the same values it
        displays.
        """
        try:
            body = _object_body(request)
            chain_str = _chain_param(body)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        try:
            steps = parse_chain(chain_str)
            tokens = expand_chain(self.rack, steps)
        except ChainError as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

        return HttpResponse.json({"chain": chain_str, "tokens": tokens})

    async def handle_resolve_intent(self, request: HttpRequest) -> HttpResponse:
        """Resolves a natural language prompt into a structured parameter modulation plan."""
        from .resolver import IntentResolver, ResolverError

        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        prompt = body.get("prompt")
        if not prompt:
            return HttpResponse.json({"error": "missing required 'prompt' parameter in request body"}, status=400)

        resolver = IntentResolver(rack=self.rack)
        try:
            plan = resolver.resolve(prompt)
            return HttpResponse.json(plan.to_dict())
        except ResolverError as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_get_telemetry(self, request: HttpRequest) -> HttpResponse:
        """Single consolidated telemetry endpoint returning session, routing, DSP and governance matrices."""
        matrix = self.mcp.handle_tool_call("apparat_governance_matrix", {})
        stress = 1.0 - min(self.session.health.health, self.session.health.trust)
        return HttpResponse.json({
            "session": {
                "session_id": self.session.session_id,
                "stress": round(stress, 3),
                "health": round(self.session.health.health, 3),
                "trust": round(self.session.health.trust, 3),
                "circuit_state": self.session.routing.circuit_state.value,
                "active_route": self.session.routing.active_route,
                "backoff_delay_s": round(self.session.routing.current_backoff_delay_s, 2),
                "rate_limit_rps": round(self.session.routing.current_rate_limit_rps, 1),
                "chain_dsl": self.session.dsp.to_chain_dsl(),
                "dsp": {
                    "reverb_decay": self.session.dsp.reverb_decay,
                    "reverb_wet": self.session.dsp.reverb_wet,
                    "lpf_cutoff": self.session.dsp.lpf_cutoff,
                    "radius": self.session.dsp.radius,
                },
            },
            "governance": matrix,
            "timestamp": time.time(),
        })

    # ---------------------------------------------------------------- compliance
    #
    # All four routes are GET and read-only by construction. There is
    # deliberately no route that signs an acknowledgement: a gate reachable over
    # the same surface it guards is not a gate, and an HTTP client is exactly the
    # wrong authority to assert that a human read the terms.

    def _load_policy(self) -> tuple[Any, Any]:
        """Load and verify the policy, or raise a clean user error.

        Read fresh on each request rather than cached at construction, so a
        document edited on disk is reflected without restarting the server —
        the surface is a window onto the tree, not a snapshot of it.
        """
        from .compliance import PolicyError, load_and_validate
        from .paths import workspace_root as _ws_root

        try:
            root = _ws_root()
        except Exception:
            root = Path(__file__).resolve().parent.parent
        try:
            return load_and_validate(root)
        except PolicyError as exc:
            # Missing/malformed policy is deployment error (500) distinct from bad client input (400)
            raise PolicyError(f"policy could not be loaded: {exc}") from exc

    async def handle_compliance_policy(self, request: HttpRequest) -> HttpResponse:
        """The whole policy document, as loaded and structurally validated."""
        try:
            policy, _ = self._load_policy()
        except Exception as exc:
            from .compliance import PolicyError as _PE

            status = 500 if isinstance(exc, _PE) else 500
            return HttpResponse.json({"error": str(exc)}, status=status)
        return HttpResponse.json(policy.to_dict())

    async def handle_compliance_verify(self, request: HttpRequest) -> HttpResponse:
        """Resolve every claim in the policy against the working tree.

        Returns the measurement record, so a failing claim is reported the same
        way every other measurement in this package reports — including
        ``unmeasured`` entries carrying their reason.
        """
        try:
            _, record = self._load_policy()
        except Exception as exc:
            from .compliance import PolicyError as _PE

            status = 500 if isinstance(exc, _PE) else 500
            return HttpResponse.json({"error": str(exc)}, status=status)
        return HttpResponse.json(record.to_dict())

    async def handle_compliance_documents(self, request: HttpRequest) -> HttpResponse:
        """The governance documents, with on-disk presence resolved per entry."""
        try:
            policy, _ = self._load_policy()
        except Exception as exc:
            return HttpResponse.json({"error": str(exc)}, status=500)
        from .paths import workspace_root as _ws2

        try:
            root = _ws2()
        except Exception:
            root = Path(__file__).resolve().parent.parent
        docs = []
        for doc in policy.documents:
            entry = doc.to_dict()
            entry["present"] = (root / doc.path).is_file()
            docs.append(entry)
        return HttpResponse.json(
            {
                "documents": docs,
                "present": sum(1 for d in docs if d["present"]),
                "total": len(docs),
            }
        )

    async def handle_compliance_acknowledgement(self, request: HttpRequest) -> HttpResponse:
        """Current acknowledgement state. Reports; never grants.

        ``satisfied`` is false until an operator records their acknowledgement
        out of band. Nothing reachable from this server can change it.
        """
        try:
            policy, _ = self._load_policy()
        except Exception as exc:
            return HttpResponse.json({"error": str(exc)}, status=500)
        ack = policy.acknowledgement.to_dict()
        ack["grantable_here"] = False
        ack["how_to_satisfy"] = (
            "An operator sets signed_by, signed_at and acknowledged_ids in "
            "policy/policy.json. See ONBOARDING.md step 5."
        )
        return HttpResponse.json(ack)

    async def handle_governance_matrix(self, request: HttpRequest) -> HttpResponse:
        """Emits real-time governance metrics, allow/deny rates, pending HITL tasks, and audit trails."""
        matrix = self.mcp.handle_tool_call("apparat_governance_matrix", {})
        return HttpResponse.json(matrix)

    async def handle_governance_classify(self, request: HttpRequest) -> HttpResponse:
        """Classifies an input intent through deep pattern analysis and sine-compression noise gating."""
        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_classify_call", body)
        return HttpResponse.json(res)

    async def handle_governance_pipeline(self, request: HttpRequest) -> HttpResponse:
        """Executes full 6-phase Apparat SISA lifecycle with snapshot journal."""
        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        try:
            report = self.mcp.handle_tool_call("apparat_execute_pipeline", body)
            return HttpResponse.json(report)
        except (BoardError, ChainError, ValueError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_governance_hitl(self, request: HttpRequest) -> HttpResponse:
        """Operator approves or rejects a pending HITL call."""
        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_hitl_decision", body)
        return HttpResponse.json(res)

    async def handle_governance_rollback(self, request: HttpRequest) -> HttpResponse:
        """Rolls back state using a cryptographic rollback token."""
        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_rollback", body)
        return HttpResponse.json(res)

    async def handle_mcp_tools(self, request: HttpRequest) -> HttpResponse:
        """Lists available MCP governance tools adhering to the Model Context Protocol specification."""
        return HttpResponse.json({"tools": self.mcp.get_tool_definitions()})

    async def handle_mcp_call(self, request: HttpRequest) -> HttpResponse:
        """Dispatches an MCP tool call."""
        try:
            body = _object_body(request)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        tool_name = body.get("name")
        args = body.get("arguments", {})
        if not tool_name:
            return HttpResponse.json({"error": "missing 'name' parameter for MCP tool call"}, status=400)
        if not isinstance(args, dict):
            return HttpResponse.json(
                {"error": f"'arguments' must be a JSON object, got {type(args).__name__}"},
                status=400,
            )
        result = self.mcp.handle_tool_call(tool_name, args)
        return HttpResponse.json({"result": result})

    async def handle_mcp_sse(self, request: HttpRequest) -> HttpResponse:
        """SSE initialization / endpoint discovery for MCP clients."""
        return HttpResponse.json({
            "status": "ready",
            "protocol": "mcp-jsonrpc-2.0",
            "endpoint": "/api/mcp",
            "tools_count": len(self.mcp.get_tool_definitions()),
            "resources_count": len(self.mcp.get_resource_definitions()),
            "prompts_count": len(self.mcp.get_prompt_definitions()),
        })

    async def handle_mcp_jsonrpc(self, request: HttpRequest) -> HttpResponse:
        """Processes standard JSON-RPC 2.0 requests over HTTP/SSE."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }, status=400)

        # handle_jsonrpc_message is typed for a single request object and calls
        # .get() directly, so a top-level array (a JSON-RPC batch) would raise
        # AttributeError -> 500. Batching is not implemented; refuse it in the
        # protocol's own vocabulary rather than crashing.
        if not isinstance(body, dict):
            return HttpResponse.json({
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32600,
                    "message": (
                        "Invalid Request: expected a JSON-RPC request object, got "
                        f"{type(body).__name__} (batch requests are not supported)"
                    ),
                },
            }, status=400)

        response_dict = self.mcp.handle_jsonrpc_message(body)
        if response_dict is None:
            return HttpResponse(status=204)
        return HttpResponse.json(response_dict)

    # -------------------------------------------------------------------------
    # Static studio surface
    # -------------------------------------------------------------------------

    def _serve_static(self, path: str) -> HttpResponse | None:
        """Resolve a GET path under xobpm/studio/. Returns None to fall through
        to the ordinary 404 — never an error page that echoes the path back.

        Fails closed at every step: no extension outside the allow-list is
        served (refuse, don't guess), and the resolved candidate must land
        inside `_STUDIO_ROOT` after resolution, which rules out `..` traversal
        and symlink escapes alike.
        """
        if not _STUDIO_ROOT.is_dir():
            return None

        # _STUDIO_ROOT is the doc root: "/" -> index.html, "/studio.js" ->
        # studio/studio.js, matching the relative asset links index.html uses.
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        candidate = (_STUDIO_ROOT / rel).resolve()

        try:
            candidate.relative_to(_STUDIO_ROOT)
        except ValueError:
            return None

        content_type = _STATIC_CONTENT_TYPES.get(candidate.suffix)
        if content_type is None or not candidate.is_file():
            return None

        return HttpResponse.raw(candidate.read_bytes(), content_type)

    # -------------------------------------------------------------------------
    # Core HTTP Protocol Dispatcher
    # -------------------------------------------------------------------------

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        t_start = time.time()
        method, path = "UNKNOWN", "/"
        response = HttpResponse(status=500)
        try:
            # Read request line
            line = await reader.readline()
            if not line:
                writer.close()
                return

            req_line = line.decode("utf-8", errors="replace").strip()
            parts = req_line.split()
            if len(parts) < 2:
                writer.close()
                return

            method, raw_url = parts[0].upper(), parts[1]
            parsed = urlparse(raw_url)
            path = parsed.path
            query = parse_qs(parsed.query)

            # Read headers
            headers: dict[str, str] = {}
            while True:
                h_line = await reader.readline()
                if not h_line or h_line == b"\r\n" or h_line == b"\n":
                    break
                decoded = h_line.decode("utf-8", errors="replace").strip()
                if ":" in decoded:
                    k, v = decoded.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            # Read body — guard malformed Content-Length as 400, not silent drop
            try:
                content_length = int(headers.get("content-length", 0))
            except (ValueError, TypeError):
                response = HttpResponse.json({"error": "invalid Content-Length header"}, status=400)
                res_lines = [f"HTTP/1.1 {response.status} Bad Request"]
                if response.headers:
                    for hk, hv in response.headers.items():
                        res_lines.append(f"{hk}: {hv}")
                res_lines.append("\r\n")
                writer.write("\r\n".join(res_lines).encode("utf-8"))
                if response.body:
                    writer.write(response.body)
                await writer.drain()
                return

            # Apply API safeguards (host validation & payload size boundary)
            host_header = headers.get("host", "127.0.0.1")
            try:
                validate_host(host_header)
                validate_payload_size(content_length)
            except GuardrailViolationError as g_err:
                response = HttpResponse.json(g_err.to_dict(), status=g_err.status_code)
                # Live access log to console
                t_elapsed_ms = (time.time() - t_start) * 1000.0
                print(f"[{time.strftime('%H:%M:%S')}] ✕ {method} {path} → {response.status} ({t_elapsed_ms:.2f}ms) [GUARDRAIL: {g_err.guardrail}]", file=sys.stderr, flush=True)
                res_lines = [f"HTTP/1.1 {response.status} Guardrail Refusal"]
                if response.headers:
                    for hk, hv in response.headers.items():
                        res_lines.append(f"{hk}: {hv}")
                res_lines.append("\r\n")
                writer.write("\r\n".join(res_lines).encode("utf-8"))
                if response.body:
                    writer.write(response.body)
                await writer.drain()
                return

            body = b""
            if content_length > 0:
                body = await reader.readexactly(content_length)

            # Handle OPTIONS for CORS preflight
            if method == "OPTIONS":
                response = HttpResponse(
                    status=204,
                    headers={
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization",
                        "Content-Length": "0",
                    }
                )
            else:
                handler = self._routes.get((method, path))
                if handler:
                    req = HttpRequest(method=method, path=path, query=query, headers=headers, body=body)
                    try:
                        response = await handler(req)
                    except (BoardError, ChainError, KnobError, PedalError, EmitError, PatchError, PlacementError) as exc:
                        response = HttpResponse.json({"error": str(exc), "type": exc.__class__.__name__}, status=422)
                    except GuardrailViolationError as exc:
                        response = HttpResponse.json(exc.to_dict(), status=exc.status_code)
                    except Exception as exc:
                        logger.exception("Error handling %s %s", method, path)
                        response = HttpResponse.json({"error": f"internal server error: {exc}"}, status=500)
                elif method == "GET" and (static := self._serve_static(path)) is not None:
                    response = static
                else:
                    response = HttpResponse.json({"error": f"route not found: {method} {path}"}, status=404)

            # Live access log with request-id correlation
            t_elapsed_ms = (time.time() - t_start) * 1000.0
            req_id = headers.get("x-request-id") or headers.get("x-correlation-id") or f"{int(t_start*1000)%100000:05d}"
            icon = "✓" if response.status < 400 else "✕"
            print(f"[{time.strftime('%H:%M:%S')}] {icon} {method} {path} → {response.status} ({t_elapsed_ms:.2f}ms) id={req_id}", file=sys.stderr, flush=True)
            # Echo request id back for correlation
            if response.headers is not None:
                response.headers["X-Request-Id"] = req_id
            else:
                response.headers = {"X-Request-Id": req_id}

            # Write response
            status_text = {
                200: "OK",
                204: "No Content",
                400: "Bad Request",
                404: "Not Found",
                422: "Unprocessable Entity",
                500: "Internal Server Error",
            }.get(response.status, "OK")

            res_lines = [f"HTTP/1.1 {response.status} {status_text}"]
            if response.headers:
                for hk, hv in response.headers.items():
                    res_lines.append(f"{hk}: {hv}")
            res_lines.append("\r\n")

            header_bytes = "\r\n".join(res_lines).encode("utf-8")
            writer.write(header_bytes)
            if response.body:
                writer.write(response.body)
            await writer.drain()
        except Exception as exc:
            logger.debug("Client connection error: %s", exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception as exc:
                # The peer is already gone in the common case; this is cleanup,
                # not a path that should ever propagate. Log rather than pass so
                # a genuinely unexpected close failure is still visible.
                logger.debug("Error awaiting writer close: %s", exc)

    async def handle_get_workflow(self, request: HttpRequest) -> HttpResponse:
        """Inspect active ecosystem topology and baseline workflow status."""
        from .workflow_adapter import run_pipeline_workflow

        report = run_pipeline_workflow(smoothing=0.5, fail_fast=True)
        return HttpResponse.json(report)

    async def handle_run_workflow(self, request: HttpRequest) -> HttpResponse:
        """Trigger an ecosystem sanity sweep or inter-node interaction check."""
        from .workflow_adapter import run_pipeline_workflow

        try:
            body = _object_body(request)
            smoothing = _float_param(body, "smoothing", 0.75)
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        fail_fast = bool(body.get("fail_fast", True))
        node = body.get("node")
        interaction = body.get("check_interaction")

        report = run_pipeline_workflow(
            smoothing=smoothing,
            fail_fast=fail_fast,
            target_node=node,
            check_interaction=interaction,
        )
        return HttpResponse.json(report)

    async def handle_datagraph_synthesize(self, request: HttpRequest) -> HttpResponse:
        """Synthesizes flat metrics into tabular frames and derived statistics."""
        try:
            body = _object_body(request)
            records = body.get("records", [])
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        validate_metric_records(records)
        metric_keys = body.get("metric_keys")
        index_col = body.get("index_col")
        synthesized = synthesize_metrics(records, metric_keys=metric_keys, index_col=index_col)
        result = {
            "total_records": synthesized.total_records,
            "dimensions": synthesized.dimensions,
            "health_index": synthesized.health_index,
            "summary_stats": synthesized.summary_stats,
            "correlation_matrix": synthesized.correlation_matrix,
        }
        return HttpResponse.json(redact_sensitive_content(result))

    async def handle_datagraph_visualize(self, request: HttpRequest) -> HttpResponse:
        """Transforms flat metrics into visual datagraph structures."""
        try:
            body = _object_body(request)
            records = body.get("records", [])
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        validate_metric_records(records)
        title = str(body.get("title", "xobpm Context Visualizer"))
        style_dark = bool(body.get("style_dark", True))
        synthesized = synthesize_metrics(records)
        datagraph = render_visual_datagraph(synthesized, title=title, style_dark=style_dark)
        return HttpResponse.json({
            "data_uri": datagraph.to_data_uri(),
            "image_format": datagraph.image_format,
            "metadata": datagraph.metadata,
            "structural_components": datagraph.structural_components,
        })

    async def handle_context_visualizer(self, request: HttpRequest) -> HttpResponse:
        """Tailored context visualizer combining data synthesis and structural rendering."""
        try:
            body = _object_body(request)
            records = body.get("records", [])
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        validate_metric_records(records)
        title = str(body.get("title", "xobpm Context Visualizer"))
        raw = transform_context_visualizer(records, context_label=title)
        return HttpResponse.json(redact_sensitive_content(raw))

    async def handle_governance_check(self, request: HttpRequest) -> HttpResponse:
        """Evaluates an action against safety and governance classification rules."""
        try:
            body = _object_body(request)
            name = str(body.get("name", ""))
        except _BadRequest as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        if not name:
            return HttpResponse.json({"error": "name parameter required"}, status=400)
        source_id = str(body.get("source_id", "operator://console"))
        mutating = bool(body.get("mutating", False))
        classifier = PatternClassifier()
        result = classifier.classify(raw_intent=name, parameters={}, source_id=source_id, mutating=mutating)
        return HttpResponse.json(result.to_dict())

    async def start(self, host: str = "127.0.0.1", port: int = 8080) -> asyncio.Server:
        """Starts the async/await HTTP server bound strictly to localhost."""
        validate_host(host)
        self.server = await asyncio.start_server(self.handle_client, host, port, reuse_address=True)
        return self.server

    async def stop(self) -> None:
        """Gracefully stops the server."""
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None

def run_api_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    """Synchronous entrypoint to run the async API server."""
    # Configure structured logging for library loggers (timeout_gate, spatial, etc.)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    async def _main():
        app = XobpmApiServer()
        server = await app.start(host=host, port=port)
        print(f"★ xobpm REST API server listening on http://{host}:{port}")
        print(f"  Studio:    http://{host}:{port}/")
        print("  Endpoints: /api/health | /api/rack | /api/session | /api/session/health | /api/chain/resolve | /api/chain/emit | /api/chain/run")
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\nxobpm: API server stopped.")

if __name__ == "__main__":
    from .env import DEFAULT_HOST, DEFAULT_PORT, ENV_HOST, ENV_PORT, get_env_int, get_env_str

    host = get_env_str(ENV_HOST, DEFAULT_HOST)
    port = get_env_int(ENV_PORT, DEFAULT_PORT)
    run_api_server(host=host, port=port)
