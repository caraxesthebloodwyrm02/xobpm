"""xobpm — a pedalboard control surface for agent automation.

The problem xobpm addresses is that a large codebase's parameters are scattered.
In this workspace alone, adding one galvastron command means editing six places,
adding one mangrove phase means editing four, and four unreconciled configuration
idioms coexist.

xobpm gathers those parameters into one surface and gives them a musician's
interface:

* a :class:`~xobpm.knob.Knob` is one typed, ranged parameter
* a :class:`~xobpm.pedal.Pedal` is a named unit of knobs wired to something real
* a :class:`~xobpm.board.Board` is an ordered chain of pedals
* a sweep turns one knob setting into many, so a board resolves into a batch
* an emitter renders that batch as env, argv, a JSON patch, a phrase, or a plan

It deliberately does not become a fifth configuration idiom. It compiles down
into the four that already exist.
"""

from __future__ import annotations

# New intelligence layer imports
from . import (
    bias,
    compliance,
    datagraph,
    fastapi_app,
    guardrails,
    measure,
    modality,
    pos_engine,
    proximity,
    spatial,
    synthesis,
    timeout_gate,
    verify_render,
)
from ._version import __version__
from .api import HttpRequest, HttpResponse, XobpmApiServer, run_api_server
from .apparat_bridge import ApparatExecutionReport, ApparatPhase, ApparatWiringEngine
from .argv_semantic_index import ArgvSemanticIndexer, ParsedArgvToken, SemanticCandidate
from .automation import (
    AutomationController,
    AutomationFrame,
    build_automation_rack,
    build_massano_transition_board,
    build_spatial_expansion_board,
    build_strobe_isolation_board,
    build_sunrise_washout_board,
    fx,
    make_crossover_pedal,
    make_delay_pedal,
    make_filter_pedal,
    make_reverb_pedal,
    make_spatial_pedal,
    make_thermal_washout_pedal,
)
from .binding import (
    ArgvBinding,
    Binding,
    BindingError,
    EnvBinding,
    JsonBinding,
    PhraseBinding,
    PythonBinding,
    binding_from_dict,
)
from .board import DEFAULT_MAX_FRAMES, Board, BoardError, Frame
from .callables import FX_SOURCE, FxError, dotted_target, executable_report, fx_pedal
from .chain import ChainError, Step, parse_chain, parse_step, render_chain
from .constraint_harness import ConstraintHarness, DataSynthesisResult, ParityResult
from .customclass import CustomClass, MythosClass
from .datagraph import (
    SynthesizedFrame,
    VisualDatagraph,
    render_visual_datagraph,
    synthesize_metrics,
    transform_context_visualizer,
)
from .dsp_adapter import EasyEffectsPresetGenerator, PipeWireLinkManager
from .emit import EmitError, actions_for, emit
from .gemini_bridge import GeminiInteractionsBridge, GeminiLiveApiBridge
from .governance import (
    ClassificationVerdict,
    GovernanceLedger,
    GovernedCallResult,
    PatternClassifier,
    RecognitionFactor,
    ReversibilityLevel,
    RollbackToken,
)
from .guardrails import (
    ApiGuardrailConfig,
    GuardrailViolationError,
    SlidingWindowRateLimiter,
    redact_sensitive_content,
    validate_chain_complexity,
    validate_command_safety,
    validate_host,
    validate_metric_records,
    validate_payload_size,
)
from .knob import Knob, KnobError, KnobRangeError, KnobTypeError
from .mcp_server import XobpmMcpServer
from .modulation import ModulationWindow, cruise_function
from .patch import PatchError, Rig, load_rack, load_rig, save_rack, save_rig
from .pedal import Pedal, PedalError, Rack
from .resolver import IntentResolutionPlan, IntentResolver, ResolverError, resolve_intent
from .run import FrameResult, classify, run_frames
from .runtime_intel import (
    NUDGE,
    TemporalContext,
    TemporalEvent,
    contextualize,
    grounded_insight,
    infer_runtime_signal,
    interpret_env_call,
    named_call,
    session_events_to_temporal,
)
from .security import canonical_payload, sign_payload, verify_signature
from .session import (
    AudioDSPParams,
    CircuitState,
    LiveSession,
    NetworkRoutingParams,
    SessionHealthParams,
    create_live_session,
)
from .sweep import ExpSweep, LinearSweep, SetSweep, Sweep, SweepError, WaveSweep
from .workflow_adapter import run_pipeline_workflow

__all__ = [
    "DEFAULT_MAX_FRAMES",
    "FX_SOURCE",
    "ApparatExecutionReport",
    "ApparatPhase",
    "ApparatWiringEngine",
    "ArgvBinding",
    "AudioDSPParams",
    "AutomationController",
    "AutomationFrame",
    "Binding",
    "BindingError",
    "Board",
    "BoardError",
    "ChainError",
    "CircuitState",
    "ClassificationVerdict",
    "EasyEffectsPresetGenerator",
    "EmitError",
    "EnvBinding",
    "ExpSweep",
    "Frame",
    "FrameResult",
    "FxError",
    "GeminiInteractionsBridge",
    "GeminiLiveApiBridge",
    "GovernanceLedger",
    "GovernedCallResult",
    "HttpRequest",
    "HttpResponse",
    "IntentResolutionPlan",
    "IntentResolver",
    "JsonBinding",
    "Knob",
    "KnobError",
    "KnobRangeError",
    "KnobTypeError",
    "LinearSweep",
    "LiveSession",
    "ModulationWindow",
    "NetworkRoutingParams",
    "NUDGE",
    "PatchError",
    "PatternClassifier",
    "Pedal",
    "PedalError",
    "PhraseBinding",
    "PipeWireLinkManager",
    "PythonBinding",
    "Rack",
    "RecognitionFactor",
    "ResolverError",
    "ReversibilityLevel",
    "Rig",
    "RollbackToken",
    "SessionHealthParams",
    "SetSweep",
    "Step",
    "Sweep",
    "SweepError",
    "TemporalContext",
    "TemporalEvent",
    "WaveSweep",
    "XobpmApiServer",
    "XobpmMcpServer",
    "__version__",
    "actions_for",
    "binding_from_dict",
    "build_automation_rack",
    "build_massano_transition_board",
    "build_spatial_expansion_board",
    "build_strobe_isolation_board",
    "build_sunrise_washout_board",
    "classify",
    "create_live_session",
    "contextualize",
    "canonical_payload",
    "cruise_function",
    "grounded_insight",
    "infer_runtime_signal",
    "interpret_env_call",
    "dotted_target",
    "emit",
    "executable_report",
    "fx",
    "fx_pedal",
    "load_rack",
    "load_rig",
    "make_crossover_pedal",
    "make_delay_pedal",
    "make_filter_pedal",
    "make_reverb_pedal",
    "make_spatial_pedal",
    "make_thermal_washout_pedal",
    "named_call",
    "session_events_to_temporal",
    "parse_chain",
    "parse_step",
    "render_chain",
    "resolve_intent",
    "run_api_server",
    "run_frames",
    "sign_payload",
    "run_pipeline_workflow",
    "save_rack",
    "save_rig",
    # New intelligence layer exports
    "bias",
    "synthesis",
    "spatial",
    "timeout_gate",
    "pos_engine",
    "datagraph",
    "fastapi_app",
    "SynthesizedFrame",
    "VisualDatagraph",
    "ArgvSemanticIndexer",
    "ParsedArgvToken",
    "SemanticCandidate",
    "CustomClass",
    "MythosClass",
    "ConstraintHarness",
    "ParityResult",
    "DataSynthesisResult",
    "synthesize_metrics",
    "render_visual_datagraph",
    "transform_context_visualizer",
    # Measurement layer — the three dimensional lenses
    "measure",
    "modality",
    "proximity",
    # Compliance layer — policy as data, plus its three renderings
    "compliance",
    "verify_render",
    # Guardrails layer — API-scoped safeguards
    "guardrails",
    "ApiGuardrailConfig",
    "GuardrailViolationError",
    "SlidingWindowRateLimiter",
    "validate_host",
    "validate_payload_size",
    "validate_chain_complexity",
    "validate_command_safety",
    "validate_metric_records",
    "redact_sensitive_content",
    "verify_signature",
]
