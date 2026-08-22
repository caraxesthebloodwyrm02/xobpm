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
import os
import sys
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

from ._version import __version__
from .automation import build_automation_rack
from .board import Board, BoardError
from .chain import ChainError
from .pedal import Rack
from .session import LiveSession, create_live_session

logger = logging.getLogger("xobpm.api")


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
    headers: dict[str, str] = None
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


class XobpmApiServer:
    """Async/await REST API server for xobpm parameter surfaces and telemetry."""

    def __init__(self, rack: Rack | None = None, session: LiveSession | None = None):
        from .apparat_bridge import ApparatWiringEngine
        from .governance import GovernanceLedger
        from .mcp_server import XobpmMcpServer

        self.rack = rack or build_automation_rack()
        self.session = session or create_live_session("live-master-01")
        self.ledger = GovernanceLedger()
        self.engine = ApparatWiringEngine(rack=self.rack, session=self.session, ledger=self.ledger)
        self.mcp = XobpmMcpServer(engine=self.engine)
        self.server: asyncio.Server | None = None
        self._routes: dict[tuple[str, str], Callable[[HttpRequest], Coroutine[Any, Any, HttpResponse]]] = {}
        self._register_routes()

    def _register_routes(self) -> None:
        self._routes[("GET", "/api/health")] = self.handle_health
        self._routes[("GET", "/api/rack")] = self.handle_get_rack
        self._routes[("GET", "/api/session")] = self.handle_get_session
        self._routes[("GET", "/api/telemetry")] = self.handle_get_telemetry
        self._routes[("POST", "/api/session/health")] = self.handle_modulate_health
        self._routes[("POST", "/api/session/recover")] = self.handle_recover_session
        self._routes[("POST", "/api/chain/resolve")] = self.handle_resolve_chain
        self._routes[("POST", "/api/intent/resolve")] = self.handle_resolve_intent

        # Governance & Apparat MCP Routes
        self._routes[("GET", "/api/governance/matrix")] = self.handle_governance_matrix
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
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        delta_health = float(body.get("delta_health", 0.0))
        delta_trust = float(body.get("delta_trust", 0.0))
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
            body = request.json()
        except ValueError:
            body = {}

        boost = float(body.get("boost", 0.50))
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
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)

        chain_str = body.get("chain")
        if not chain_str:
            return HttpResponse.json({"error": "missing required 'chain' parameter in request body"}, status=400)

        max_frames = int(body.get("max_frames", 256))
        try:
            board = Board.from_chain("api_board", chain_str, max_frames=max_frames)
            frames = board.resolve(self.rack)
            return HttpResponse.json({
                "chain": chain_str,
                "frame_count": len(frames),
                "frames": [f.to_dict() for f in frames],
            })
        except (ChainError, BoardError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_resolve_intent(self, request: HttpRequest) -> HttpResponse:
        """Resolves a natural language prompt into a structured parameter modulation plan."""
        from .resolver import IntentResolver, ResolverError

        try:
            body = request.json()
        except ValueError as exc:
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

    async def handle_governance_matrix(self, request: HttpRequest) -> HttpResponse:
        """Emits real-time governance metrics, allow/deny rates, pending HITL tasks, and audit trails."""
        matrix = self.mcp.handle_tool_call("apparat_governance_matrix", {})
        return HttpResponse.json(matrix)

    async def handle_governance_classify(self, request: HttpRequest) -> HttpResponse:
        """Classifies an input intent through deep pattern analysis and sine-compression noise gating."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_classify_call", body)
        return HttpResponse.json(res)

    async def handle_governance_pipeline(self, request: HttpRequest) -> HttpResponse:
        """Executes full 6-phase Apparat SISA lifecycle with snapshot journal."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        try:
            report = self.mcp.handle_tool_call("apparat_execute_pipeline", body)
            return HttpResponse.json(report)
        except (BoardError, ChainError, ValueError) as exc:
            return HttpResponse.json({"error": str(exc)}, status=422)

    async def handle_governance_hitl(self, request: HttpRequest) -> HttpResponse:
        """Operator approves or rejects a pending HITL call."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_hitl_decision", body)
        return HttpResponse.json(res)

    async def handle_governance_rollback(self, request: HttpRequest) -> HttpResponse:
        """Rolls back state using a cryptographic rollback token."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        res = self.mcp.handle_tool_call("apparat_rollback", body)
        return HttpResponse.json(res)

    async def handle_mcp_tools(self, request: HttpRequest) -> HttpResponse:
        """Lists available MCP governance tools adhering to the Model Context Protocol specification."""
        return HttpResponse.json({"tools": self.mcp.get_tool_definitions()})

    async def handle_mcp_call(self, request: HttpRequest) -> HttpResponse:
        """Dispatches an MCP tool call."""
        try:
            body = request.json()
        except ValueError as exc:
            return HttpResponse.json({"error": str(exc)}, status=400)
        tool_name = body.get("name")
        args = body.get("arguments", {})
        if not tool_name:
            return HttpResponse.json({"error": "missing 'name' parameter for MCP tool call"}, status=400)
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

        response_dict = self.mcp.handle_jsonrpc_message(body)
        if response_dict is None:
            return HttpResponse(status=204)
        return HttpResponse.json(response_dict)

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

            # Read body
            content_length = int(headers.get("content-length", 0))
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
                    except Exception as exc:
                        logger.exception("Error handling %s %s", method, path)
                        response = HttpResponse.json({"error": f"internal server error: {exc}"}, status=500)
                else:
                    response = HttpResponse.json({"error": f"route not found: {method} {path}"}, status=404)

            # Live access log to console
            t_elapsed_ms = (time.time() - t_start) * 1000.0
            icon = "✓" if response.status < 400 else "✕"
            print(f"[{time.strftime('%H:%M:%S')}] {icon} {method} {path} → {response.status} ({t_elapsed_ms:.2f}ms)", file=sys.stderr, flush=True)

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

        body = request.json()
        smoothing = float(body.get("smoothing", 0.75))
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

    async def start(self, host: str = "127.0.0.1", port: int = 8080) -> asyncio.Server:
        """Starts the async/await HTTP server bound strictly to localhost."""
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
    async def _main():
        app = XobpmApiServer()
        server = await app.start(host=host, port=port)
        print(f"★ xobpm REST API server listening on http://{host}:{port}")
        print("  Endpoints: /api/health | /api/rack | /api/session | /api/session/health | /api/chain/resolve")
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\nxobpm: API server stopped.")


if __name__ == "__main__":
    port = int(os.environ.get("XOBPM_PORT", "8080"))
    run_api_server(host="127.0.0.1", port=port)
