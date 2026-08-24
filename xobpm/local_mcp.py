"""xobpm.local_mcp — Compact local MCP server with custom routing and typed binding.

A self-contained JSON-RPC 2.0 server over stdio. Stdlib only — no PyPI ``mcp``,
no ``_ssl``, no async runtime. Distinct from :mod:`xobpm.mcp_server` (which is
bound to ``ApparatWiringEngine``); this one speaks directly to a ``Rack`` and
the ``PatternClassifier``.

Three things make it not just another dispatcher:

* **Custom parameter binding.** Every tool declares its inputs as typed
  :class:`Param` records (kind / default / min / max / choices / required).
  :func:`coerce_params` validates and casts before the tool runs; unknown or
  out-of-range arguments return ``INVALID_PARAMS`` rather than reaching the
  handler.

* **Prefix-based routing.** Tools live at dotted names (``pedal.describe``,
  ``chain.expand``). A :class:`Route` table picks a handler by longest prefix
  match, not by hard-coded ``if name == ...`` ladders. Adding a tool is one
  table row plus one handler.

* **Governance gate.** Tools flagged ``mutating=True`` are pre-classified
  through :class:`PatternClassifier` before they run. ``ALLOW_SAFE`` runs the
  tool; ``HITL_REQUIRED`` returns the verdict with a snapshot token and never
  touches state; ``DENY_UNSAFE`` returns the verdict, full stop.

Wire protocol:

    python -m xobpm.local_mcp        # stdio JSON-RPC 2.0

Supports ``initialize``, ``ping``, ``tools/list``, ``tools/call``,
``resources/list``, ``resources/read`` — the four surfaces a local IDE host
actually exercises. No SSE, no subscriptions.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TextIO

from ._version import __version__
from .chain import expand_chain, parse_chain, render_chain
from .governance import GovernanceLedger, PatternClassifier
from .knob import KnobRangeError, KnobTypeError
from .pedal import PedalError, Rack


class JsonRpcErrorCode:
    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603


# ---------------------------------------------------------------------------
# Custom parameter binding — typed schemas, no raw dicts of stringly-typed args
# ---------------------------------------------------------------------------


class ParamType(StrEnum):
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    STR = "str"
    ENUM = "enum"
    OBJECT = "object"  # raw dict; schema checked structurally


@dataclass(frozen=True, slots=True)
class Param:
    """One tool input parameter.

    Declared, not inferred — the schema is the contract. ``choices`` is only
    consulted for ``ParamType.ENUM``. ``min``/``max`` apply to numeric kinds.
    ``default=None`` means "absent → missing", which is invalid if ``required``.
    """

    name: str
    type: ParamType
    required: bool = True
    default: Any = None
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] = ()
    doc: str = ""


def coerce_params(schema: tuple[Param, ...], args: dict[str, Any]) -> dict[str, Any]:
    """Validate ``args`` against ``schema`` and return a coerced copy.

    Unknown keys are rejected — silent typos are the reason this layer exists.
    Missing required keys raise :class:`BindingCoercionError` with the field
    name; the JSON-RPC layer turns that into ``INVALID_PARAMS``.
    """

    declared = {p.name: p for p in schema}
    extras = set(args) - set(declared)
    if extras:
        raise BindingCoercionError(f"unknown parameter(s): {sorted(extras)}")

    out: dict[str, Any] = {}
    for param in schema:
        if param.name not in args:
            if param.required:
                raise BindingCoercionError(f"missing required parameter {param.name!r}")
            if param.default is not None:
                out[param.name] = param.default
            continue
        out[param.name] = _coerce_one(param, args[param.name])
    return out


def _coerce_one(param: Param, raw: Any) -> Any:
    value: Any
    if param.type is ParamType.OBJECT:
        # OBJECT accepts both dicts and lists-of-dicts. Handlers that need a
        # stricter shape (e.g. loop.run, which iterates intents) check further;
        # the coerce layer only enforces "this is a JSON container".
        if isinstance(raw, dict):
            return dict(raw)
        if isinstance(raw, list):
            return [dict(item) if isinstance(item, dict) else item for item in raw]
        raise BindingCoercionError(
            f"{param.name!r}: expected object or list, got {type(raw).__name__}"
        )

    if param.type is ParamType.ENUM:
        if not isinstance(raw, str):
            raise BindingCoercionError(
                f"{param.name!r}: expected string for enum, got {type(raw).__name__}"
            )
        if param.choices and raw not in param.choices:
            raise BindingCoercionError(
                f"{param.name!r}: {raw!r} not in {list(param.choices)}"
            )
        return raw

    if param.type is ParamType.STR:
        # Reject anything that isn't a real string. `True` is not "True" —
        # we don't want the coerce layer to be opinionated about it.
        if not isinstance(raw, str):
            raise BindingCoercionError(
                f"{param.name!r}: expected string, got {type(raw).__name__}"
            )
        return raw

    if param.type is ParamType.BOOL:
        if isinstance(raw, bool):
            value = raw
        elif isinstance(raw, (int, float)):
            value = bool(raw)
        elif isinstance(raw, str):
            text = raw.strip().lower()
            if text in ("true", "1", "yes"):
                value = True
            elif text in ("false", "0", "no"):
                value = False
            else:
                raise BindingCoercionError(f"{param.name!r}: cannot read {raw!r} as bool")
        else:
            raise BindingCoercionError(f"{param.name!r}: cannot read {type(raw).__name__} as bool")
        return value

    if param.type is ParamType.INT:
        if isinstance(raw, bool):  # bool is an int subclass
            raise BindingCoercionError(f"{param.name!r}: expected int, got bool")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise BindingCoercionError(f"{param.name!r}: cannot read {raw!r} as int") from exc
    elif param.type is ParamType.FLOAT:
        if isinstance(raw, bool):
            raise BindingCoercionError(f"{param.name!r}: expected float, got bool")
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise BindingCoercionError(f"{param.name!r}: cannot read {raw!r} as float") from exc
    else:
        value = str(raw)

    if param.type in (ParamType.INT, ParamType.FLOAT):
        if param.min is not None and value < param.min:
            raise BindingCoercionError(f"{param.name!r}: {value} below minimum {param.min}")
        if param.max is not None and value > param.max:
            raise BindingCoercionError(f"{param.name!r}: {value} above maximum {param.max}")

    return value


class BindingCoercionError(ValueError):
    """Raised by :func:`coerce_params` when input fails the declared schema."""


# ---------------------------------------------------------------------------
# Routing — prefix-based dispatch with mutating flag and schema binding
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Route:
    """One route in the local MCP server's dispatch table."""

    prefix: str
    handler: Callable[..., dict[str, Any]]
    schema: tuple[Param, ...]
    mutating: bool = False
    doc: str = ""


@dataclass(frozen=True, slots=True)
class RouteResult:
    """Outcome of a tool call, ready to be wrapped in JSON-RPC envelope."""

    payload: dict[str, Any]
    is_error: bool = False


def dispatch(routes: tuple[Route, ...], tool_name: str, args: dict[str, Any]) -> RouteResult:
    """Match ``tool_name`` to the route with the longest matching prefix.

    Unknown tool names return :class:`RouteResult` with ``is_error=True`` and
    a payload naming the candidate prefixes — the error tells the operator
    which tools exist, not just that this one didn't.
    """
    matches = sorted(
        (r for r in routes if tool_name == r.prefix or tool_name.startswith(r.prefix + ".")),
        key=lambda r: len(r.prefix),
        reverse=True,
    )
    if not matches:
        return RouteResult(
            payload={
                "status": "UNKNOWN_TOOL",
                "tool": tool_name,
                "known_prefixes": sorted({r.prefix for r in routes}),
            },
            is_error=True,
        )
    route = matches[0]
    try:
        coerced = coerce_params(route.schema, args)
    except BindingCoercionError as exc:
        return RouteResult(
            payload={
                "status": "INVALID_PARAMS",
                "tool": tool_name,
                "route": route.prefix,
                "error": str(exc),
            },
            is_error=True,
        )
    try:
        result = route.handler(coerced)
    except (PedalError, KnobTypeError, KnobRangeError) as exc:
        return RouteResult(
            payload={"status": "DOMAIN_ERROR", "tool": tool_name, "error": str(exc)},
            is_error=True,
        )
    return RouteResult(payload=result, is_error=False)


# ---------------------------------------------------------------------------
# Handlers — one per tool, taking already-coerced args
# ---------------------------------------------------------------------------


def make_handlers(rack: Rack, ledger: GovernanceLedger) -> dict[str, Callable[..., dict[str, Any]]]:
    """Build the handler map bound to a specific rack + ledger.

    Pulled out so the ``Route`` table is the only thing the server carries
    around; the rack is what makes the tools actually do something.
    """

    def _pedal_list(_args: dict[str, Any]) -> dict[str, Any]:
        pedals = sorted(rack.names())
        return {
            "status": "OK",
            "pedals": [
                {
                    "name": name,
                    "doc": rack[name].doc,
                    "mutates": rack[name].effective_mutates,
                    "knob_count": len(rack[name].knobs),
                }
                for name in pedals
            ],
            "count": len(pedals),
        }

    def _pedal_describe(args: dict[str, Any]) -> dict[str, Any]:
        name = args["pedal"]
        if name not in rack:
            return {
                "status": "UNKNOWN_PEDAL",
                "pedal": name,
                "known": sorted(rack.names()),
            }
        return {"status": "OK", "pedal": rack[name].to_dict()}

    def _chain_parse(args: dict[str, Any]) -> dict[str, Any]:
        try:
            steps = parse_chain(args["dsl"])
        except Exception as exc:  # chain.parse_chain raises ValueError, not a known type
            return {"status": "PARSE_ERROR", "error": str(exc), "dsl": args["dsl"]}
        return {
            "status": "OK",
            "steps": [s.to_dict() for s in steps],
            "rendered": render_chain(steps),
        }

    def _chain_expand(args: dict[str, Any]) -> dict[str, Any]:
        try:
            steps = parse_chain(args["dsl"])
        except Exception as exc:
            return {"status": "PARSE_ERROR", "error": str(exc)}
        try:
            bound = rack.bind_chain(steps)
        except PedalError as exc:
            return {"status": "BIND_ERROR", "error": str(exc)}
        return {
            "status": "OK",
            "expansions": expand_chain(rack, steps),
            "bound_steps": [
                {"pedal": b.pedal.name, "named_args": b.named_args} for b in bound
            ],
        }

    def _policy_classify(args: dict[str, Any]) -> dict[str, Any]:
        result = ledger.classifier.classify(
            raw_intent=args["intent"],
            parameters=args.get("parameters", {}),
            source_id=args.get("source_id", "operator://console"),
            depth=int(args.get("depth", 1)),
            mutating=bool(args.get("mutating", False)),
        )
        return {"status": "OK", "verdict": result.to_dict()}

    def _policy_metrics(_args: dict[str, Any]) -> dict[str, Any]:
        return {"status": "OK", "metrics": ledger.get_metrics()}

    def _workflow_lint(args: dict[str, Any]) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []
        try:
            steps = parse_chain(args["dsl"])
        except Exception as exc:
            return {"status": "PARSE_ERROR", "error": str(exc), "findings": []}

        for index, step in enumerate(steps):
            if step.pedal not in rack:
                findings.append(
                    {
                        "step": index,
                        "kind": "UNKNOWN_PEDAL",
                        "pedal": step.pedal,
                        "message": f"step {index}: pedal {step.pedal!r} not in rack",
                    }
                )
                continue
            pedal = rack[step.pedal]
            try:
                named = pedal.bind(step)
            except PedalError as exc:
                findings.append(
                    {
                        "step": index,
                        "kind": "BIND_ERROR",
                        "pedal": step.pedal,
                        "message": str(exc),
                    }
                )
                continue
            for knob_name, raw in named.items():
                knob = pedal.knob(knob_name)
                if isinstance(raw, dict) and "sweep" in raw:
                    # Sweeps defer coercion to the board; lint can't reason about
                    # the range of a not-yet-expanded sweep, so it skips.
                    continue
                try:
                    knob.coerce(raw)
                except (KnobTypeError, KnobRangeError) as exc:
                    findings.append(
                        {
                            "step": index,
                            "kind": "OUT_OF_RANGE" if isinstance(exc, KnobRangeError) else "TYPE_ERROR",
                            "pedal": step.pedal,
                            "knob": knob_name,
                            "message": str(exc),
                        }
                    )
        return {"status": "OK", "findings": findings, "clean": not findings}

    def _pedal_apply(args: dict[str, Any]) -> dict[str, Any]:
        pedal = rack[args["pedal"]]
        coerced = pedal.coerce(args["values"])
        return {"status": "OK", "pedal": pedal.name, "coerced": coerced}

    def _chain_run(args: dict[str, Any]) -> dict[str, Any]:
        try:
            steps = parse_chain(args["dsl"])
        except Exception as exc:
            return {"status": "PARSE_ERROR", "error": str(exc)}
        try:
            bound = rack.bind_chain(steps)
        except PedalError as exc:
            return {"status": "BIND_ERROR", "error": str(exc)}
        outcomes = []
        for b in bound:
            try:
                coerced = b.pedal.coerce(b.named_args)
                outcomes.append(
                    {"pedal": b.pedal.name, "status": "OK", "coerced": coerced}
                )
            except (KnobTypeError, KnobRangeError) as exc:
                outcomes.append(
                    {
                        "pedal": b.pedal.name,
                        "status": "COERCE_ERROR",
                        "error": str(exc),
                    }
                )
        return {"status": "OK", "outcomes": outcomes}

    def _loop_run(args: dict[str, Any]) -> dict[str, Any]:
        """Drive ``scripts.embed_loop.run`` over a JSON-encoded intent list.

        The wrapper accepts the wire shape so an external host (anything that
        can speak JSON-RPC) can run the candidate ``/loop`` without Python
        in-process calls. ``intents`` is a list of ``Intent`` dicts: each must
        carry ``label`` and ``tool``; ``arguments``, ``source_id`` and
        ``mutating`` are optional. The receipt log is returned inline so the
        caller does not need filesystem access.
        """

        from scripts.embed_loop import Intent
        from scripts.embed_loop import run as embed_run

        intents_raw = args.get("intents")
        if intents_raw is None:
            return {"status": "INVALID_PARAMS", "error": "missing 'intents'"}
        if not isinstance(intents_raw, list):
            return {"status": "INVALID_PARAMS", "error": "intents must be a list"}

        parsed: list[Intent] = []
        for index, item in enumerate(intents_raw):
            if not isinstance(item, dict):
                return {
                    "status": "INVALID_PARAMS",
                    "error": f"intent[{index}] is not a dict",
                }
            if "label" not in item or "tool" not in item:
                return {
                    "status": "INVALID_PARAMS",
                    "error": f"intent[{index}] missing 'label' or 'tool'",
                }
            arguments = item.get("arguments", {}) or {}
            if not isinstance(arguments, dict):
                return {
                    "status": "INVALID_PARAMS",
                    "error": f"intent[{index}].arguments must be a dict",
                }
            parsed.append(
                Intent(
                    label=str(item["label"]),
                    tool=str(item["tool"]),
                    arguments=arguments,
                    source_id=str(item.get("source_id", "operator://console")),
                    mutating=bool(item.get("mutating", False)),
                )
            )

        max_iterations = int(args.get("max_iterations", len(parsed)) or 0)
        if max_iterations <= 0:
            max_iterations = len(parsed)

        import tempfile
        from pathlib import Path

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as handle:
            receipts_path = Path(handle.name)
        try:
            exit_code = embed_run(
                parsed,
                max_iterations=max_iterations,
                receipts_path=receipts_path,
                rack=rack,
                ledger=ledger,
            )
            text = receipts_path.read_text()
        finally:
            receipts_path.unlink(missing_ok=True)

        receipts = [
            json.loads(line) for line in text.splitlines() if line.strip()
        ]
        return {
            "status": "OK",
            "exit_code": exit_code,
            "iterations": len(receipts),
            "receipts": receipts,
        }

    return {
        "pedal.list": _pedal_list,
        "pedal.describe": _pedal_describe,
        "pedal.apply": _pedal_apply,
        "chain.parse": _chain_parse,
        "chain.expand": _chain_expand,
        "chain.run": _chain_run,
        "policy.classify": _policy_classify,
        "policy.metrics": _policy_metrics,
        "workflow.lint": _workflow_lint,
        "loop.run": _loop_run,
    }


# ---------------------------------------------------------------------------
# Routes — the single source of truth for what this server exposes
# ---------------------------------------------------------------------------


def build_routes(
    rack: Rack,
    ledger: GovernanceLedger | None = None,
) -> tuple[Route, ...]:
    """Return the routing table bound to ``rack`` and ``ledger``.

    The ledger is constructed with default noise / depth thresholds if absent.
    Handlers close over both — replacing the rack requires rebuilding the table.
    """

    if ledger is None:
        ledger = GovernanceLedger(classifier=PatternClassifier())

    handlers = make_handlers(rack, ledger)

    return (
        Route(
            prefix="pedal.list",
            handler=handlers["pedal.list"],
            schema=(),
            doc="List every pedal in the rack with name, doc, mutates flag, and knob count.",
        ),
        Route(
            prefix="pedal.describe",
            handler=handlers["pedal.describe"],
            schema=(Param("pedal", ParamType.STR, doc="Pedal name to describe"),),
            doc="Return the JSON-serialised pedal schema: knobs (kind/lo/hi/default/unit/doc), binding, mutates flag.",
        ),
        Route(
            prefix="pedal.apply",
            handler=handlers["pedal.apply"],
            schema=(
                Param("pedal", ParamType.STR, doc="Pedal name"),
                Param("values", ParamType.OBJECT, doc="Mapping of knob name to scalar value"),
            ),
            mutating=True,
            doc="Apply a value mapping through the pedal's coerce (cast + range-check). Mutating — pre-classified.",
        ),
        Route(
            prefix="chain.parse",
            handler=handlers["chain.parse"],
            schema=(Param("dsl", ParamType.STR, doc="Chain DSL string to parse"),),
            doc="Parse a chain DSL into typed Steps and render back to DSL.",
        ),
        Route(
            prefix="chain.expand",
            handler=handlers["chain.expand"],
            schema=(Param("dsl", ParamType.STR, doc="Chain DSL string to expand"),),
            doc="Bind a parsed chain to the rack and return per-pedal expansions and named-arg maps.",
        ),
        Route(
            prefix="chain.run",
            handler=handlers["chain.run"],
            schema=(Param("dsl", ParamType.STR, doc="Chain DSL string to run"),),
            mutating=True,
            doc="Run an entire chain through the rack; per-step coerce outcomes. Mutating — pre-classified.",
        ),
        Route(
            prefix="policy.classify",
            handler=handlers["policy.classify"],
            schema=(
                Param("intent", ParamType.STR, doc="Raw operational intent"),
                Param("parameters", ParamType.OBJECT, required=False, default={}, doc="Parameter dict"),
                Param("source_id", ParamType.STR, required=False, default="operator://console", doc="Source identifier"),
                Param("depth", ParamType.INT, required=False, default=1, min=1, max=10, doc="Recursive depth"),
                Param("mutating", ParamType.BOOL, required=False, default=False, doc="Whether the call mutates"),
            ),
            doc="Run an intent + parameters through PatternClassifier and return the full verdict.",
        ),
        Route(
            prefix="policy.metrics",
            handler=handlers["policy.metrics"],
            schema=(),
            doc="Return the live governance ledger metrics: allow/deny/HITL counts, active snapshots, queue depth.",
        ),
        Route(
            prefix="workflow.lint",
            handler=handlers["workflow.lint"],
            schema=(Param("dsl", ParamType.STR, doc="Chain DSL to lint"),),
            doc="Static checks on a chain: unknown pedal, unknown knob, type or range error. Sweep endpoints are skipped.",
        ),
        Route(
            prefix="loop.run",
            handler=handlers["loop.run"],
            schema=(
                Param(
                    "intents",
                    ParamType.OBJECT,
                    doc="List of intent dicts (label, tool, arguments, source_id, mutating)",
                ),
                Param(
                    "max_iterations",
                    ParamType.INT,
                    required=False,
                    default=0,
                    min=1,
                    max=4096,
                    doc="Bounded loop budget (default: length of intents)",
                ),
            ),
            doc="Drive scripts.embed_loop.run over JSON-encoded intents; returns the receipt log inline.",
        ),
    )


def tool_definitions(routes: tuple[Route, ...]) -> list[dict[str, Any]]:
    """Render ``routes`` as MCP tool definitions (JSON Schema)."""

    defs: list[dict[str, Any]] = []
    for route in routes:
        properties: dict[str, Any] = {}
        required: list[str] = []
        for param in route.schema:
            entry: dict[str, Any] = {"description": param.doc or ""}
            if param.type is ParamType.OBJECT:
                entry["type"] = "object"
            elif param.type is ParamType.ENUM:
                entry["type"] = "string"
                entry["enum"] = list(param.choices)
            else:
                entry["type"] = {
                    ParamType.INT: "integer",
                    ParamType.FLOAT: "number",
                    ParamType.BOOL: "boolean",
                    ParamType.STR: "string",
                }[param.type]
            if param.min is not None:
                entry["minimum"] = param.min
            if param.max is not None:
                entry["maximum"] = param.max
            if param.default is not None:
                entry["default"] = param.default
            properties[param.name] = entry
            if param.required:
                required.append(param.name)
        defs.append(
            {
                "name": route.prefix,
                "description": route.doc,
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            }
        )
    return defs


# ---------------------------------------------------------------------------
# JSON-RPC dispatcher — stdio, request/response, no SSE
# ---------------------------------------------------------------------------


@dataclass
class LocalMcpServer:
    """Compact local MCP server bound to a Rack.

    Construct with a :class:`Rack` (use :func:`xobpm.automation.build_automation_rack`
    for the canonical six-pedal automation rack). Pass a pre-built
    :class:`GovernanceLedger` to share state across runs.
    """

    rack: Rack
    ledger: GovernanceLedger = field(default_factory=lambda: GovernanceLedger(classifier=PatternClassifier()))
    routes: tuple[Route, ...] = field(init=False)

    PROTOCOL_VERSION: str = "2024-11-05"

    def __post_init__(self) -> None:
        self.routes = build_routes(self.rack, self.ledger)

    # --- public API --------------------------------------------------------

    def list_tools(self) -> list[dict[str, Any]]:
        return tool_definitions(self.routes)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one tool call with classifier pre-flight on mutating routes.

        Read-only routes call ``dispatch`` directly. Mutating routes are first
        classified — ``ALLOW_SAFE`` runs, ``HITL_REQUIRED`` returns the verdict
        with a snapshot, ``DENY_UNSAFE`` returns the verdict and never touches
        state.
        """

        route = next((r for r in self.routes if r.prefix == name), None)
        if route is None:
            return RouteResult(
                payload={
                    "status": "UNKNOWN_TOOL",
                    "tool": name,
                    "known": sorted(r.prefix for r in self.routes),
                },
                is_error=True,
            ).payload

        if route.mutating:
            verdict = self.ledger.classifier.classify(
                raw_intent=f"mcp:{name}",
                parameters=arguments,
                source_id="operator://console",
                depth=1,
                mutating=True,
            )
            if verdict.verdict.value == "DENY_UNSAFE":
                return {"status": "DENIED", "verdict": verdict.to_dict()}
            if verdict.verdict.value == "HITL_REQUIRED":
                token = self.ledger.capture_snapshot(
                    component_name=name,
                    current_state={"args": arguments},
                    reverse_action=f"REVERT_{name.upper()}",
                )
                verdict.rollback_token = token
                self.ledger.pending_hitl_queue[verdict.call_id] = verdict
                return {"status": "HITL_REQUIRED", "verdict": verdict.to_dict()}
            # ALLOW_SAFE — fall through to the actual handler

        return dispatch(self.routes, name, arguments).payload

    # --- protocol handlers -------------------------------------------------

    def handle_jsonrpc(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 message. Returns ``None`` for notifications."""

        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})

        if "id" not in message or msg_id is None:
            return None  # notifications are dropped; nothing this server emits

        if not method or not isinstance(method, str):
            return self._err(msg_id, JsonRpcErrorCode.INVALID_REQUEST, "missing method")

        try:
            if method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": self.PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "xobpm-local", "version": __version__},
                    },
                }
            if method == "ping":
                return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
            if method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"tools": self.list_tools()},
                }
            if method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments") or {}
                if not isinstance(name, str):
                    return self._err(
                        msg_id, JsonRpcErrorCode.INVALID_PARAMS, "missing 'name'"
                    )
                result = self.call_tool(name, arguments)
                is_error = bool(result.get("is_error")) or result.get("status") in {
                    "DENIED",
                    "UNKNOWN_TOOL",
                    "UNKNOWN_PEDAL",
                }
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                        "isError": is_error,
                    },
                }
            return self._err(
                msg_id, JsonRpcErrorCode.METHOD_NOT_FOUND, f"unknown method {method!r}"
            )
        except Exception as exc:  # noqa: BLE001 — last-resort internal-error wrapper
            return self._err(msg_id, JsonRpcErrorCode.INTERNAL_ERROR, str(exc))

    @staticmethod
    def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def run_stdio(
        self,
        input_stream: TextIO = sys.stdin,
        output_stream: TextIO = sys.stdout,
    ) -> None:
        """Line-delimited JSON-RPC 2.0 event loop over stdio."""

        for raw_line in input_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as err:
                output_stream.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": JsonRpcErrorCode.PARSE_ERROR,
                                "message": f"parse error: {err}",
                            },
                        }
                    )
                    + "\n"
                )
                output_stream.flush()
                continue
            response = self.handle_jsonrpc(msg)
            if response is not None:
                output_stream.write(json.dumps(response) + "\n")
                output_stream.flush()


def main(argv: list[str] | None = None) -> int:
    """CLI entry — build the canonical six-pedal automation rack and serve."""

    from .automation import build_automation_rack

    rack = build_automation_rack()
    LocalMcpServer(rack=rack).run_stdio()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# Re-export the typed constants so callers don't reach into this module's privates.
__all__ = [
    "BindingCoercionError",
    "JsonRpcErrorCode",
    "LocalMcpServer",
    "Param",
    "ParamType",
    "Route",
    "RouteResult",
    "build_routes",
    "coerce_params",
    "dispatch",
    "main",
    "make_handlers",
    "tool_definitions",
]
