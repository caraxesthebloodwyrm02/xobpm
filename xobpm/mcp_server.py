"""xobpm.mcp_server — Pure Stdlib Model Context Protocol (MCP) Server.

Implements a production-grade, zero-external-dependency JSON-RPC 2.0 MCP server
supporting universal `stdio` transport and async SSE/HTTP protocol methods:
* `initialize` / `initialized` / `ping` -> Protocol lifecycle handshake
* `tools/list` / `tools/call` -> Tool discovery and execution with standard content envelopes
* `resources/list` / `resources/read` -> Static pedalboard schemas and live telemetry URIs
* `prompts/list` / `prompts/get` -> Open generative workflows and catalyst prompts
"""

from __future__ import annotations

import copy
import functools
import json
import select
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, is_dataclass
from typing import Any, TextIO

from ._version import __version__
from .apparat_bridge import ApparatWiringEngine


class JsonRpcErrorCode:
    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603


def session_asdict(session: Any) -> dict[str, Any]:
    """Field-wise asdict for LiveSession.

    Plain `asdict` deepcopies every field in turn, so it reaches the session's
    unpicklable `_lock` directly and never consults `LiveSession.__deepcopy__`.
    Private fields are skipped for that reason.
    """
    snapshot: dict[str, Any] = {}
    for f in fields(session):
        if f.name.startswith("_"):
            continue
        value = getattr(session, f.name)
        snapshot[f.name] = asdict(value) if is_dataclass(value) else copy.deepcopy(value)
    return snapshot


class ToolTimeoutError(TimeoutError):
    """Raised when an operation exceeds its configured timeout.

    Subclasses the builtin so `except TimeoutError` catches this alongside the
    timeouts raised by board resolution.
    """


def with_timeout(timeout_sec: float) -> Callable:
    """Runs the wrapped call on a daemon thread, raising ToolTimeoutError if it overruns."""

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            result: list[Any] = []
            exception: list[BaseException] = []

            def target():
                try:
                    result.append(func(*args, **kwargs))
                except BaseException as e:  # noqa: BLE001 - re-raised on the calling thread
                    exception.append(e)

            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            thread.join(timeout=timeout_sec)

            if thread.is_alive():
                raise ToolTimeoutError(f"Operation exceeded timeout of {timeout_sec} seconds")

            if exception:
                raise exception[0]

            return result[0] if result else None

        return wrapper

    return decorator


_TEMPORAL_EVENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "A structured runtime event. event_id, kind and source are required; "
        "comparability matches on kind AND source (and circuit_state when the "
        "current event carries one)."
    ),
    "properties": {
        "event_id": {"type": "string", "description": "Stable identifier for this event."},
        "kind": {"type": "string", "description": "Event class, e.g. 'pipeline_execute'."},
        "source": {"type": "string", "description": "Originating identity."},
        "timestamp": {"type": "number", "description": "Epoch seconds; defaults to 0.0."},
        "state": {"type": "object", "description": "Arbitrary structured state."},
        "outcome": {"type": "string", "description": "Recorded result, e.g. 'ALLOW_SAFE'."},
    },
    "required": ["event_id", "kind", "source"],
}

@dataclass
class TimeoutConfig:
    """Configuration for timeout guards across MCP server operations."""

    # MCP server timeouts
    request_timeout_sec: float = 30.0  # Max time to process a single request
    idle_timeout_sec: float = 300.0    # Max idle time before server shutdown

    # xobpm operation timeouts
    chain_resolution_timeout_sec: float = 10.0  # Board.from_chain + board.resolve
    board_resolution_timeout_sec: float = 15.0  # Board.resolve only
    intent_resolution_timeout_sec: float = 5.0  # IntentResolver.resolve

    # Inference timeouts
    temporal_context_timeout_sec: float = 8.0  # contextualize + session_events_to_temporal
    grounded_insight_timeout_sec: float = 8.0  # grounded_insight
    named_call_timeout_sec: float = 5.0  # named_call
    infer_runtime_signal_timeout_sec: float = 10.0  # infer_runtime_signal

    # Fallback timeout for any operation
    default_operation_timeout_sec: float = 10.0


class XobpmMcpServer:
    """Zero-dependency Model Context Protocol (MCP) server for xobpm and Apparat SISA governance."""

    PROTOCOL_VERSION = "2024-11-05"

    def __init__(
        self,
        engine: ApparatWiringEngine | None = None,
        rack=None,
        timeout_config: TimeoutConfig | None = None,
    ):
        # The engine is the authority for the rack: the two must not diverge or
        # resource reads would describe pedals the engine cannot resolve.
        self.engine = engine or ApparatWiringEngine()
        self.rack = rack if rack is not None else self.engine.rack
        self._is_initialized = False
        self.timeout_config = timeout_config or TimeoutConfig()
        self._last_activity = 0.0

    # -------------------------------------------------------------------------
    # Tool Definitions & Handlers
    # -------------------------------------------------------------------------

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        """Returns JSON Schema tool definitions conforming to the MCP wire specification."""
        return [
            {
                "name": "apparat_classify_call",
                "description": "Dry-run verdict ONLY -- classifies an intent as ALLOW_SAFE, HITL_REQUIRED, or DENY_UNSAFE without running anything. Nothing executes and no snapshot is created, even on ALLOW_SAFE. Call this to check a verdict in advance; call apparat_execute_pipeline (which runs this same classification internally, then executes on ALLOW_SAFE) to actually run a chain.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "intent": {"type": "string", "description": "Raw operational intent or action description."},
                        "parameters": {"type": "object", "description": "Proposed input parameter dictionary."},
                        "source_id": {"type": "string", "description": "Originating source identity."},
                        "depth": {"type": "integer", "description": "Current recursive call depth."},
                        "mutating": {"type": "boolean", "description": "Whether this operation modifies system state."},
                    },
                    "required": ["intent"],
                },
            },
            {
                "name": "apparat_execute_pipeline",
                "description": "Runs an Apparat SISA 6-phase pipeline (initiate -> quantize -> filter -> scale -> render -> complete) over a xobpm DSP chain. Classifies the call first (the same check apparat_classify_call performs) and only executes past initiate on ALLOW_SAFE; HITL_REQUIRED or DENY_UNSAFE halts after initiate with no output frames. Creates a reversible snapshot for state-mutating calls. Use apparat_classify_call instead if you only want the verdict, not execution.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chain_dsl": {"type": "string", "description": "xobpm chain DSL string (e.g., 'spatial:radius=25^5000@8/series_filter:lpf_cutoff=20000^800@8')."},
                        "source_id": {"type": "string", "description": "Originating source identity."},
                        "depth": {"type": "integer", "description": "Recursive invocation depth."},
                        "mutating": {"type": "boolean", "description": "Whether this pipeline modifies active live state."},
                    },
                    "required": ["chain_dsl"],
                },
            },
            {
                "name": "apparat_hitl_decision",
                "description": "Human-in-the-loop (HITL) gate handler to approve or reject a pending state-mutating operation.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "call_id": {"type": "string", "description": "Unique call ID from the pending HITL queue."},
                        "decision": {"type": "string", "enum": ["APPROVE", "REJECT"], "description": "Operator verdict."},
                        "reason": {"type": "string", "description": "Optional rationale for the decision."},
                    },
                    "required": ["call_id", "decision"],
                },
            },
            {
                "name": "apparat_rollback",
                "description": "Reverses a previously executed state mutation using its cryptographic rollback token.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "token_id": {"type": "string", "description": "Rollback token ID generated during execution."},
                    },
                    "required": ["token_id"],
                },
            },
            {
                "name": "apparat_governance_matrix",
                "description": "Retrieves the real-time governance matrix including allow/deny rates, pending HITL tasks, active snapshot tokens, and audit metrics.",
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "xobpm_resolve_intent",
                "description": "Translates a natural language user prompt (e.g. 'tweak the @reverb and get some space', 'cut low end with @filter') into a structured parameter modulation plan without rewriting code.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Natural language instruction to resolve."},
                    },
                    "required": ["prompt"],
                },
            },
            {
                "name": "apparat_temporal_context",
                "description": "Compares a structured runtime event with bounded past parallels and returns a cautious future pattern hypothesis; it never authorizes execution.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "current": _TEMPORAL_EVENT_SCHEMA,
                        "history": {
                            "type": "array",
                            "description": "Prior structured events to compare.",
                            "items": _TEMPORAL_EVENT_SCHEMA,
                        },
                        "include_session_history": {
                            "type": "boolean",
                            "description": (
                                "Prepend this server's own session.history_events, "
                                "shaped via session_events_to_temporal, ahead of the "
                                "supplied history. Off by default -- history stays "
                                "exactly what the caller sent."
                            ),
                        },
                        "limit": {"type": "integer", "description": "Maximum comparable past events to return (1-50)."},
                    },
                    "required": ["current"],
                },
            },
            {
                "name": "apparat_named_call",
                "description": "Interprets named read-only modes such as self, memory, and CARAXES from input/output evidence into gesture data; never executes or authorizes actions.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "enum": ["self", "memory", "CARAXES"]},
                        "input_data": {"type": "object"},
                        "output_data": {"type": "object"},
                        "current_instance": {"type": "object", "description": "Optional live instance used only as grounding evidence."},
                        "threshold_override": {"type": "number", "minimum": 0, "maximum": 1, "description": "Proposed threshold; never applied by interpretation."},
                        "sustain": {"type": "number", "minimum": 0, "maximum": 1, "description": "Optional sustain value for interpretation."},
                    },
                    "required": ["name", "input_data"],
                },
            },
            {
                "name": "apparat_grounded_insight",
                "description": "Grounds bounded input/output inference in the current live instance and narrows advisory pre/post phase windows without authorizing execution.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "input_values": {"type": "array", "items": {"type": "number"}},
                        "output_values": {"type": "array", "items": {"type": "number"}},
                        "profile": {"type": "object", "description": "Optional inert modulation profile metadata."},
                        "breakpoints": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "description": "Optional normalized phase markers; data-only, no execution pause."},
                    },
                    "required": ["input_values"],
                },
            },
            {
                "name": "apparat_cruise",
                "description": "Builds an inert tail FX sweep with two pre-release nudges, constant speed, and an in-scope lane range.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "values": {"type": "array", "items": {"type": "number"}},
                        "lane_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                        "speed": {"type": "number", "exclusiveMinimum": 0},
                    },
                    "required": ["values"],
                },
            },
            {
                "name": "xobpm_interpret_env",
                "description": "Interprets a managed environment-variable proposal for synthesis or incident response without changing the process environment.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "value": {"type": ["string", "null"]},
                        "purpose": {"type": "string", "enum": ["synthesis", "incident_response"]},
                        "current_value": {"type": ["string", "null"]},
                    },
                    "required": ["name", "purpose"],
                },
            },
            {
                "name": "apparat_infer",
                "description": "Combines bounded temporal and current-instance evidence into an advisory inference without authorization authority.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "current_event": _TEMPORAL_EVENT_SCHEMA,
                        "history": {"type": "array", "items": _TEMPORAL_EVENT_SCHEMA},
                        "include_session_history": {
                            "type": "boolean",
                            "description": (
                                "Prepend this server's own session.history_events, "
                                "shaped via session_events_to_temporal, ahead of the "
                                "supplied history. Off by default -- history stays "
                                "exactly what the caller sent."
                            ),
                        },
                        "input_values": {"type": "array", "items": {"type": "number"}},
                        "output_values": {"type": "array", "items": {"type": "number"}},
                        "breakpoints": {"type": "array", "items": {"type": "number"}},
                    },
                    "required": ["current_event", "input_values"],
                },
            },
        ]

    # Per-tool timeout budgets; anything unlisted falls back to the default.
    _TOOL_TIMEOUT_FIELDS: dict[str, str] = {
        "xobpm_resolve_intent": "intent_resolution_timeout_sec",
        "apparat_execute_pipeline": "chain_resolution_timeout_sec",
        "apparat_temporal_context": "temporal_context_timeout_sec",
        "apparat_grounded_insight": "grounded_insight_timeout_sec",
        "apparat_named_call": "named_call_timeout_sec",
        "apparat_infer": "infer_runtime_signal_timeout_sec",
    }

    def handle_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatches an MCP tool invocation to its handler under the tool's timeout guard."""
        self._last_activity = time.time()
        budget = getattr(
            self.timeout_config,
            self._TOOL_TIMEOUT_FIELDS.get(tool_name, "default_operation_timeout_sec"),
        )
        try:
            return with_timeout(budget)(self._dispatch_tool_call)(tool_name, arguments)
        except ToolTimeoutError as err:
            return {"status": "ERROR", "error": f"Timeout: {err}"}

    def _dispatch_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Routes an incoming MCP tool invocation to its corresponding governance handler."""
        if tool_name == "xobpm_resolve_intent":
            from .resolver import IntentResolver

            prompt = arguments.get("prompt", "")
            resolver = IntentResolver(rack=self.engine.rack)
            plan = resolver.resolve(prompt)
            return plan.to_dict()

        elif tool_name == "apparat_temporal_context":
            from .runtime_intel import contextualize, session_events_to_temporal

            history = list(arguments.get("history", []))
            if arguments.get("include_session_history"):
                # Caller-supplied history is prepended-to, not replaced, so an
                # explicit history still narrows/extends what the live session
                # already knows rather than being silently discarded.
                history = session_events_to_temporal(self.engine.session.history_events) + history
            context = contextualize(
                arguments.get("current", {}),
                history,
                limit=int(arguments.get("limit", 5)),
            )
            return context.to_dict()

        elif tool_name == "apparat_named_call":
            from .runtime_intel import named_call

            return named_call(
                str(arguments.get("name", "")),
                input_data=arguments.get("input_data", {}),
                output_data=arguments.get("output_data"),
                current_instance=arguments.get("current_instance"),
                threshold_override=arguments.get("threshold_override"),
                sustain=arguments.get("sustain"),
            )

        elif tool_name == "apparat_grounded_insight":
            from .runtime_intel import grounded_insight

            return grounded_insight(
                session_asdict(self.engine.session),
                input_values=arguments.get("input_values", []),
                output_values=arguments.get("output_values"),
                profile=arguments.get("profile"),
                breakpoints=arguments.get("breakpoints"),
            )

        elif tool_name == "apparat_cruise":
            from .modulation import cruise_function

            lane_range = arguments.get("lane_range", (0.0, 1.0))
            return cruise_function(
                arguments.get("values", []),
                lane_range=tuple(lane_range),
                speed=float(arguments.get("speed", 1.0)),
            )

        elif tool_name == "xobpm_interpret_env":
            from .runtime_intel import interpret_env_call

            return interpret_env_call(
                str(arguments.get("name", "")),
                value=arguments.get("value"),
                purpose=str(arguments.get("purpose", "")),
                current_value=arguments.get("current_value"),
            )

        elif tool_name == "apparat_infer":
            from .runtime_intel import infer_runtime_signal, session_events_to_temporal

            history = list(arguments.get("history", []))
            if arguments.get("include_session_history"):
                history = session_events_to_temporal(self.engine.session.history_events) + history
            return infer_runtime_signal(
                session_asdict(self.engine.session),
                current_event=arguments.get("current_event", {}),
                history=history,
                input_values=arguments.get("input_values", []),
                output_values=arguments.get("output_values"),
                breakpoints=arguments.get("breakpoints"),
            )

        elif tool_name == "apparat_classify_call":
            intent = arguments.get("intent", "")
            params = arguments.get("parameters", {})
            source_id = arguments.get("source_id", "operator://console")
            depth = int(arguments.get("depth", 1))
            mutating = bool(arguments.get("mutating", False))

            result = self.engine.ledger.classifier.classify(
                raw_intent=intent,
                parameters=params,
                source_id=source_id,
                depth=depth,
                mutating=mutating,
            )
            return result.to_dict()

        elif tool_name == "apparat_execute_pipeline":
            chain_dsl = arguments.get("chain_dsl", "")
            source_id = arguments.get("source_id", "operator://console")
            depth = int(arguments.get("depth", 1))
            mutating = bool(arguments.get("mutating", False))

            report = self.engine.run_governed_pipeline(
                chain_dsl=chain_dsl,
                source_id=source_id,
                depth=depth,
                mutating=mutating,
            )
            return asdict(report)

        elif tool_name == "apparat_hitl_decision":
            call_id = arguments.get("call_id", "")
            decision = arguments.get("decision", "REJECT").upper()
            reason = arguments.get("reason", "Operator decision")

            if decision == "APPROVE":
                approved = self.engine.ledger.approve_hitl(call_id)
                if approved:
                    return {"status": "APPROVED", "call": approved.to_dict()}
                return {"status": "NOT_FOUND", "error": f"Call ID {call_id} not in pending queue."}
            else:
                rejected = self.engine.ledger.reject_hitl(call_id, reason=reason)
                if rejected:
                    return {"status": "REJECTED", "call": rejected.to_dict()}
                return {"status": "NOT_FOUND", "error": f"Call ID {call_id} not in pending queue."}

        elif tool_name == "apparat_rollback":
            token_id = arguments.get("token_id", "")
            restored = self.engine.ledger.rollback(token_id)
            if restored is not None:
                for k, v in restored.items():
                    if hasattr(self.engine.session.dsp, k):
                        setattr(self.engine.session.dsp, k, v)
                return {
                    "status": "ROLLED_BACK",
                    "token_id": token_id,
                    "restored_state": restored,
                    "active_chain_dsl": self.engine.session.dsp.to_chain_dsl(),
                }
            return {"status": "ERROR", "error": f"Invalid or already reverted token ID {token_id}."}

        elif tool_name == "apparat_governance_matrix":
            metrics = self.engine.ledger.get_metrics()
            pending = [call.to_dict() for call in self.engine.ledger.pending_hitl_queue.values()]
            recent_audit = [call.to_dict() for call in self.engine.ledger.call_history[-10:]]
            return {
                "metrics": metrics,
                "pending_hitl_queue": pending,
                "recent_audit_log": recent_audit,
            }

        else:
            return {"status": "ERROR", "error": f"Unknown MCP tool {tool_name!r}"}

    # -------------------------------------------------------------------------
    # Resource Definitions & Handlers
    # -------------------------------------------------------------------------

    def get_resource_definitions(self) -> list[dict[str, Any]]:
        """Returns the list of exposed MCP resources."""
        return [
            {
                "uri": "xobpm://schemas/pedals",
                "name": "Standard Pedalboard Knobs & Schemas",
                "description": "Complete specification of all 6 DSP pedals, typed knobs, units, and ranges.",
                "mimeType": "application/json",
            },
            {
                "uri": "xobpm://presets/catalog",
                "name": "Standard Automation Board Presets",
                "description": "Predefined transition boards (sunrise_washout, spatial_expansion, strobe_isolation, massano_transition).",
                "mimeType": "application/json",
            },
            {
                "uri": "xobpm://templates/easyeffects",
                "name": "EasyEffects JSON Preset Template",
                "description": "Standard EasyEffects output preset template mapping filters, equalizer, and reverb.",
                "mimeType": "application/json",
            },
            {
                "uri": "xobpm://apparat/phases",
                "name": "Apparat SISA Phase Contracts",
                "description": "Formal specification of Apparat's 6-phase state execution lifecycle.",
                "mimeType": "text/markdown",
            },
            {
                "uri": "xobpm://live/session",
                "name": "Live Session Telemetry & Circuit State",
                "description": "Real-time session health, operational trust, rate limit, and routing circuit state.",
                "mimeType": "application/json",
            },
            {
                "uri": "xobpm://live/governance",
                "name": "Live Apparat Governance Matrix",
                "description": "Real-time allow/deny ratios, active snapshots, pending HITL tasks, and audit logs.",
                "mimeType": "application/json",
            },
            {
                "uri": "xobpm://apparat/assets",
                "name": "Apparat Runtime Function Assets",
                "description": "Declared Apparat phases, governance functions, temporal context tool, and attribution nudge.",
                "mimeType": "application/json",
            },
        ]

    def handle_resource_read(self, uri: str) -> dict[str, Any]:
        """Fetches resource content for a given URI."""
        if uri == "xobpm://schemas/pedals":
            pedals_data = {}
            for name, pedal in self.engine.rack.pedals.items():
                pedals_data[name] = {
                    "name": pedal.name,
                    "doc": pedal.doc,
                    "mutates": pedal.effective_mutates,
                    "knobs": {k.name: {"kind": k.kind, "lo": k.lo, "hi": k.hi, "default": k.default, "unit": k.unit} for k in pedal.knobs},
                }
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(pedals_data, indent=2),
                    }
                ]
            }

        elif uri == "xobpm://presets/catalog":
            from .automation import (
                build_massano_transition_board,
                build_spatial_expansion_board,
                build_strobe_isolation_board,
                build_sunrise_washout_board,
            )
            catalog = {
                "sunrise_washout": build_sunrise_washout_board(steps=16).render_chain(),
                "spatial_expansion": build_spatial_expansion_board(steps=16).render_chain(),
                "strobe_isolation": build_strobe_isolation_board(steps=16).render_chain(),
                "massano_transition": build_massano_transition_board(steps=16).render_chain(),
            }
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(catalog, indent=2),
                    }
                ]
            }

        elif uri == "xobpm://templates/easyeffects":
            from .board import Frame
            from .dsp_adapter import EasyEffectsPresetGenerator
            template = EasyEffectsPresetGenerator.frame_to_preset(Frame(0, {}, {}), preset_name="template")
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(template, indent=2),
                    }
                ]
            }

        elif uri == "xobpm://apparat/phases":
            phases_md = (
                "# Apparat SISA 6-Phase Execution Lifecycle\n\n"
                "1. **`INITIATE`**: SISA bootstrap validation, recognition scoring, noise filtering.\n"
                "2. **`QUANTIZE`**: Discretizes continuous parameter sweeps into discrete frames.\n"
                "3. **`FILTER`**: Enforces pedal-level safety boundaries and least-privilege checks.\n"
                "4. **`SCALE`**: Integrates dynamic exponential backoff, rate-limiting, and space creation.\n"
                "5. **`RENDER`**: Compiles batch execution plans and patch specifications.\n"
                "6. **`COMPLETE`**: Commits transaction ledger and emits SHA-256 cryptographic audit hashes.\n"
            )
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "text/markdown",
                        "text": phases_md,
                    }
                ]
            }

        elif uri == "xobpm://live/session":
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(self.engine.session.to_dict(), indent=2),
                    }
                ]
            }

        elif uri == "xobpm://live/governance":
            matrix = self.handle_tool_call("apparat_governance_matrix", {})
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(matrix, indent=2),
                    }
                ]
            }

        elif uri == "xobpm://apparat/assets":
            from .runtime_intel import NUDGE

            assets = {
                "phases": [
                    "initiate",
                    "quantize",
                    "filter",
                    "scale",
                    "render",
                    "complete",
                ],
                "functions": [
                    "apparat_classify_call",
                    "apparat_execute_pipeline",
                    "apparat_hitl_decision",
                    "apparat_rollback",
                    "apparat_governance_matrix",
                    "apparat_temporal_context",
                    "apparat_named_call",
                    "apparat_grounded_insight",
                ],
                "nudge": NUDGE,
                "constraint": "Temporal interpretation is advisory; local governance and execution gates remain authoritative.",
            }
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(assets, indent=2),
                    }
                ]
            }

        else:
            raise ValueError(f"Resource URI not found: {uri!r}")

    # -------------------------------------------------------------------------
    # Prompt Definitions & Handlers
    # -------------------------------------------------------------------------

    def get_prompt_definitions(self) -> list[dict[str, Any]]:
        """Returns open generative workflow prompts acting as catalysts."""
        return [
            {
                "name": "sunrise_washout",
                "description": "Generative acoustic sunrise riser catalyst. Parameterizes solar elevation, thermal radiance, lowpass sweeps, and shimmer diffusion.",
                "arguments": [
                    {"name": "steps", "description": "Number of sweep steps (default: 16)", "required": False},
                    {"name": "target_elevation", "description": "Target solar elevation in degrees (default: 0.0)", "required": False},
                ],
            },
            {
                "name": "dynamic_space_creation",
                "description": "Generative space creation catalyst. Throttles rate-limit and stretches exponential backoff and reverb blooming when services degrade.",
                "arguments": [
                    {"name": "stress_level", "description": "Simulated stress level from 0.0 to 1.0", "required": False},
                ],
            },
            {
                "name": "governed_dsp_mutation",
                "description": "Guided workflow for safe, reversible DSP parameter mutation through Apparat SISA governance.",
                "arguments": [
                    {"name": "target_pedal", "description": "Target DSP pedal (spatial, series_filter, reverb_shimmer, etc.)", "required": True},
                ],
            },
        ]

    def handle_prompt_get(self, prompt_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Renders prompt messages for a given prompt template."""
        if prompt_name == "sunrise_washout":
            steps = arguments.get("steps", 16)
            elev = arguments.get("target_elevation", 0.0)
            text = (
                f"You are conducting a sunrise washout transition over {steps} steps toward {elev}° solar elevation.\n"
                "Use `apparat_execute_pipeline` with a chain sweeping `thermal_washout`, `series_filter:lpf_cutoff`, and `reverb_shimmer`.\n"
                "Remember: Apparat governs the state transitions, parameter quantization, and reversibility at the structural level."
            )
            return {
                "description": "Sunrise Washout Riser Catalyst",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        elif prompt_name == "dynamic_space_creation":
            stress = arguments.get("stress_level", 0.75)
            text = (
                f"Operational stress has reached {stress}. Create space by modulating rate-limits quadratically and expanding reverb decay.\n"
                "Inspect `xobpm://live/session` to evaluate current routing circuit state."
            )
            return {
                "description": "Dynamic Space Creation Catalyst",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        elif prompt_name == "governed_dsp_mutation":
            pedal = arguments.get("target_pedal", "spatial")
            text = (
                f"Prepare a parameter mutation for pedal {pedal!r}.\n"
                "1. First call `apparat_classify_call` to check sine-compression noise and obtain safety verdict.\n"
                "2. If HITL_REQUIRED, present the snapshot token to the operator for review before execution."
            )
            return {
                "description": "Governed DSP Mutation Workflow",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        else:
            raise ValueError(f"Unknown prompt name: {prompt_name!r}")

    # -------------------------------------------------------------------------
    # Core JSON-RPC 2.0 Dispatcher
    # -------------------------------------------------------------------------

    def handle_jsonrpc_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Processes a single JSON-RPC 2.0 request or notification and returns the response dictionary."""
        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})

        # 1. Notifications (no 'id' field or id is None)
        if "id" not in message or msg_id is None:
            if method == "notifications/initialized" or method == "initialized":
                self._is_initialized = True
            return None

        # 2. Requests
        if not method or not isinstance(method, str):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": JsonRpcErrorCode.INVALID_REQUEST, "message": "Missing method in request"},
            }

        try:
            if method == "initialize":
                self._is_initialized = True
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": self.PROTOCOL_VERSION,
                        "capabilities": {
                            "tools": {},
                            "resources": {"subscribe": False, "listChanged": False},
                            "prompts": {"listChanged": False},
                            "logging": {},
                        },
                        "serverInfo": {
                            "name": "xobpm",
                            "version": __version__,
                        },
                    },
                }

            elif method == "ping":
                return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

            elif method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"tools": self.get_tool_definitions()},
                }

            elif method == "tools/call":
                tool_name = params.get("name")
                tool_args = params.get("arguments", {})
                if not tool_name:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": JsonRpcErrorCode.INVALID_PARAMS, "message": "Missing 'name' in tools/call"},
                    }
                valid_tool_names = {t["name"] for t in self.get_tool_definitions()}
                if tool_name not in valid_tool_names:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": JsonRpcErrorCode.INVALID_PARAMS, "message": f"Unknown MCP tool {tool_name!r}"},
                    }
                result = self.handle_tool_call(tool_name, tool_args)
                is_error = result.get("status") in ["ERROR", "DENIED", "REJECTED"] or result.get("verdict") == "DENY_UNSAFE"
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                        "isError": is_error,
                    },
                }

            elif method == "resources/list":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"resources": self.get_resource_definitions()},
                }

            elif method == "resources/read":
                uri = params.get("uri")
                if not uri:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": JsonRpcErrorCode.INVALID_PARAMS, "message": "Missing 'uri' in resources/read"},
                    }
                content = self.handle_resource_read(uri)
                return {"jsonrpc": "2.0", "id": msg_id, "result": content}

            elif method == "prompts/list":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"prompts": self.get_prompt_definitions()},
                }

            elif method == "prompts/get":
                prompt_name = params.get("name")
                prompt_args = params.get("arguments", {})
                if not prompt_name:
                    return {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": JsonRpcErrorCode.INVALID_PARAMS, "message": "Missing 'name' in prompts/get"},
                    }
                res = self.handle_prompt_get(prompt_name, prompt_args)
                return {"jsonrpc": "2.0", "id": msg_id, "result": res}

            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": JsonRpcErrorCode.METHOD_NOT_FOUND,
                        "message": f"Method {method!r} not found",
                    },
                }

        except ValueError as val_err:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": JsonRpcErrorCode.INVALID_PARAMS, "message": str(val_err)},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": JsonRpcErrorCode.INTERNAL_ERROR, "message": f"Internal server error: {exc}"},
            }

    # -------------------------------------------------------------------------
    # Stdio Transport Runner
    # -------------------------------------------------------------------------

    @staticmethod
    def _is_selectable(stream: TextIO) -> bool:
        """True when the stream exposes a real descriptor select() can wait on."""
        try:
            stream.fileno()
        except Exception:
            return False
        return True

    def _process_stdio_line(self, line_str: str, output_stream: TextIO) -> None:
        """Decodes one line, dispatches it, and writes any response."""
        try:
            msg = json.loads(line_str)
        except json.JSONDecodeError as err:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": JsonRpcErrorCode.PARSE_ERROR, "message": f"Parse error: {err}"},
            }
            output_stream.write(json.dumps(err_resp) + "\n")
            output_stream.flush()
            return

        response = self.handle_jsonrpc_message(msg)
        if response is not None:
            output_stream.write(json.dumps(response) + "\n")
            output_stream.flush()

    def run_stdio_server(self, input_stream: TextIO = sys.stdin, output_stream: TextIO = sys.stdout) -> None:
        """Executes the line-delimited JSON-RPC 2.0 event loop over stdio.

        The idle-timeout shutdown needs a descriptor to poll, so it applies only to
        real streams; in-memory streams are read straight through to EOF.
        """
        self._last_activity = time.time()

        if not self._is_selectable(input_stream):
            for line in input_stream:
                line_str = line.strip()
                if line_str:
                    self._process_stdio_line(line_str, output_stream)
            return

        while True:
            if time.time() - self._last_activity > self.timeout_config.idle_timeout_sec:
                idle_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": JsonRpcErrorCode.INTERNAL_ERROR,
                        "message": "Server idle timeout exceeded",
                    },
                }
                output_stream.write(json.dumps(idle_resp) + "\n")
                output_stream.flush()
                break

            if input_stream in select.select([input_stream], [], [], 1.0)[0]:
                line = input_stream.readline()
                if not line:
                    break

                line_str = line.strip()
                if line_str:
                    self._last_activity = time.time()
                    self._process_stdio_line(line_str, output_stream)
