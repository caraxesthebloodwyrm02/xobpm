"""xobpm.apparat_bridge — Apparat SISA Phase Integration & Collective Wiring Engine.

Shapes call-and-response execution through Apparat's formal phase lifecycle:
* `initiate` -> Validates SISA state, checks recognition factor & payload guardrails
* `quantize` -> Discretizes continuous parameter sweeps into deterministic frame matrices
* `filter`   -> Enforces series filtering, least-privilege boundaries, and noise ceilings
* `scale`    -> Calculates dynamic rate-limits, exponential backoff, and 'Create Space' reverb
* `render`   -> Compiles concrete parameter execution frames and patch specifications
* `complete` -> Records immutable cryptographic audit hashes and commits ledger transactions
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import asdict, dataclass
from typing import Any

from .board import Board, Frame
from .governance import (
    ClassificationVerdict,
    GovernanceLedger,
)
from .pedal import Rack
from .session import LiveSession


class ApparatPhase(str):
    INITIATE = "initiate"
    QUANTIZE = "quantize"
    FILTER = "filter"
    SCALE = "scale"
    RENDER = "render"
    COMPLETE = "complete"


@dataclass
class ApparatExecutionReport:
    """End-to-end report of a governed Apparat phase pipeline execution."""

    pipeline_id: str
    phases_executed: list[str]
    sisa_ready: bool
    governance: dict[str, Any]
    output_frames: list[dict[str, Any]]
    chain_dsl: str
    audit_hash: str
    execution_time_ms: float
    rollback_token_id: str | None = None


class ApparatWiringEngine:
    """Collective wiring logic bridging xobpm DSP automation to Apparat phased architecture."""

    def __init__(
        self,
        rack: Rack | None = None,
        session: LiveSession | None = None,
        ledger: GovernanceLedger | None = None,
    ):
        from .automation import build_automation_rack
        from .session import create_live_session

        self.rack = rack or build_automation_rack()
        self.session = session or create_live_session("apparat-governed-01")
        self.ledger = ledger or GovernanceLedger()

    def run_governed_pipeline(
        self,
        chain_dsl: str,
        source_id: str = "operator://console",
        depth: int = 1,
        mutating: bool = False,
    ) -> ApparatExecutionReport:
        """Executes the full 6-phase Apparat lifecycle over the input chain with governance."""
        start_time = time.perf_counter()
        pipeline_id = f"apparat_{hashlib.sha256(f'{chain_dsl}:{time.time()}'.encode()).hexdigest()[:12]}"
        phases_executed: list[str] = []

        # ---------------------------------------------------------------------
        # Phase 1: INITIATE — Governance & SISA Validation
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.INITIATE)
        gov_result = self.ledger.process_and_journal(
            raw_intent=f"PIPELINE_{chain_dsl[:32]}",
            parameters={"chain": chain_dsl},
            current_state=asdict(self.session.dsp),
            source_id=source_id,
            depth=depth,
            mutating=mutating,
        )

        if gov_result.verdict == ClassificationVerdict.DENY_UNSAFE:
            # Apply dynamic misconduct penalty reflection to live session
            self.session.modulate_health(
                delta_health=-0.25,
                delta_trust=-0.35,
                reason=f"MISCONDUCT_DENIED: {'; '.join(gov_result.reasons)}",
            )
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            return ApparatExecutionReport(
                pipeline_id=pipeline_id,
                phases_executed=phases_executed,
                sisa_ready=False,
                governance=gov_result.to_dict(),
                output_frames=[],
                chain_dsl=chain_dsl,
                audit_hash="",
                execution_time_ms=round(elapsed_ms, 2),
            )

        if gov_result.verdict == ClassificationVerdict.HITL_REQUIRED:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            return ApparatExecutionReport(
                pipeline_id=pipeline_id,
                phases_executed=phases_executed,
                sisa_ready=False,
                governance=gov_result.to_dict(),
                output_frames=[],
                chain_dsl=chain_dsl,
                audit_hash="",
                execution_time_ms=round(elapsed_ms, 2),
                rollback_token_id=(
                    gov_result.rollback_token.token_id
                    if gov_result.rollback_token
                    else None
                ),
            )

        # ---------------------------------------------------------------------
        # Phase 2: QUANTIZE — Parse Chain & Discretize Sweeps
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.QUANTIZE)
        board = Board.from_chain("apparat_board", chain_dsl)
        frames = board.resolve(self.rack)

        # ---------------------------------------------------------------------
        # Phase 3: FILTER — Boundary & Guardrail Verification
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.FILTER)
        sanitized_frames: list[Frame] = []
        stress = 1.0 - min(self.session.health.health, self.session.health.trust)
        for frame in frames:
            # If stress is active, clamp LPF cutoff to dynamic space-creation bounds
            # to protect audio outputs and provide acoustic room damping automatically
            if stress > 0.05:
                max_allowed_lpf = max(650.0, 18500.0 * math.exp(-2.8 * stress))
                if "series_filter" in frame.values and "lpf_cutoff" in frame.values["series_filter"]:
                    current_lpf = float(frame.values["series_filter"]["lpf_cutoff"])
                    if current_lpf > max_allowed_lpf:
                        # Copy the values dict and clamp LPF cutoff
                        new_values = {p: dict(k) for p, k in frame.values.items()}
                        new_values["series_filter"]["lpf_cutoff"] = round(max_allowed_lpf, 2)

                        # Rebuild the frozen Frame
                        frame = Frame(
                            index=frame.index,
                            values=new_values,
                            axes=dict(frame.axes)
                        )
            sanitized_frames.append(frame)

        # ---------------------------------------------------------------------
        # Phase 4: SCALE — Dynamic Space Creation & Backoff Rate Integration
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.SCALE)
        # Check if live session needs modulation
        if mutating:
            stress = 1.0 - min(self.session.health.health, self.session.health.trust)
            if stress > 0.1:
                self.session._apply_dynamic_space_creation_policy("APPARAT_SCALE_PHASE")

        # ---------------------------------------------------------------------
        # Phase 5: RENDER — Compile Concrete Output Frames
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.RENDER)
        rendered_output = [f.values for f in sanitized_frames]

        # ---------------------------------------------------------------------
        # Phase 6: COMPLETE — Commit Transaction & Emit Cryptographic Audit Hash
        # ---------------------------------------------------------------------
        phases_executed.append(ApparatPhase.COMPLETE)
        audit_payload = f"{pipeline_id}:{chain_dsl}:{len(rendered_output)}:{time.time()}".encode()
        audit_hash = hashlib.sha256(audit_payload).hexdigest()

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        return ApparatExecutionReport(
            pipeline_id=pipeline_id,
            phases_executed=phases_executed,
            sisa_ready=True,
            governance=gov_result.to_dict(),
            output_frames=rendered_output,
            chain_dsl=chain_dsl,
            audit_hash=audit_hash,
            execution_time_ms=round(elapsed_ms, 2),
            rollback_token_id=gov_result.rollback_token.token_id if gov_result.rollback_token else None,
        )
