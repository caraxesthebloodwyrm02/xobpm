"""xobpm.governance — Deep Pattern Analysis, Input/Output Classification & HITL Reversible Scope.

Replaces unstructured, generic prompt loops with a deterministic, governed classification
engine:
* Deep pattern analysis for safe ALLOW / DENY / HITL_REQUIRED verdicts
* Reversible execution ledger with atomic snapshot tokens and rollback capability
* Apparat-derived sine-compression noise metrics and recursion depth guards
* Source recognition confidence scoring
"""

from __future__ import annotations

import copy
import hashlib
import math
import threading
import time
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class ClassificationVerdict(StrEnum):
    ALLOW_SAFE = "ALLOW_SAFE"              # Verified read-only or pure transformation within safe bounds
    HITL_REQUIRED = "HITL_REQUIRED"        # Mutating action or threshold boundary requiring human approval
    DENY_UNSAFE = "DENY_UNSAFE"            # Out-of-bounds, high noise, depth exceeded, or policy violation


class ReversibilityLevel(StrEnum):
    DETERMINISTIC_INVERTIBLE = "DETERMINISTIC_INVERTIBLE"
    REVERSIBLE_WITH_SNAPSHOT = "REVERSIBLE_WITH_SNAPSHOT"
    IRREVERSIBLE_CONFIRM_ONLY = "IRREVERSIBLE_CONFIRM_ONLY"
    IRREVERSIBLE_DENIED = "IRREVERSIBLE_DENIED"


@dataclass(frozen=True)
class RecognitionFactor:
    """Multi-factor recognition score assessing authenticity, noise, and semantic structure."""

    source_id: str
    confidence: float          # 0.0 to 1.0
    noise_metric: float        # Apparat sine-compression noise metric [0.0, 1.0]
    depth: int
    is_trusted: bool
    details: str = ""


@dataclass
class RollbackToken:
    """Cryptographically indexed token capturing before-state for safe reversibility."""

    token_id: str
    timestamp: float
    target_component: str
    before_state: dict[str, Any]
    reverse_action: str
    applied: bool = False
    reverted: bool = False


@dataclass
class GovernedCallResult:
    """Comprehensively classified call verdict with routing metadata and reversible scope."""

    call_id: str
    verdict: ClassificationVerdict
    reversibility: ReversibilityLevel
    recognition: RecognitionFactor
    sanitized_input: dict[str, Any]
    reasons: list[str]
    raw_intent: str = ""
    rollback_token: RollbackToken | None = None
    execution_plan: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "raw_intent": self.raw_intent,
            "source_id": self.recognition.source_id if self.recognition else None,
            "verdict": self.verdict.value,
            "reversibility": self.reversibility.value,
            "recognition": asdict(self.recognition) if self.recognition else {},
            "sanitized_input": self.sanitized_input,
            "reasons": self.reasons,
            "rollback_token_id": self.rollback_token.token_id if self.rollback_token else None,
            "execution_plan": self.execution_plan,
            "created_at": self.created_at,
        }


DEFAULT_TRUSTED_SOURCES: frozenset[str] = frozenset(
    {
        "operator://console",
        "node://edge-audio-ingress-01",
        "apparat://sisa",
    }
)
"""Origins recognised without a human in the loop.

Deliberately NOT environment-overridable, unlike ``XOBPM_NOISE_THRESHOLD`` and
``XOBPM_MAX_DEPTH``: an env var that widens trust is a privilege-escalation
vector. An unrecognised origin is gated even on a read-only call, because
``source_id`` is self-asserted and a read discloses live session state.
"""

TRUSTED_SOURCE_PREFIXES: tuple[str, ...] = ("gemini://",)
"""Whole families trusted by prefix, regardless of ``trusted_sources``.

Kept beside the default set because this rule is invisible from the
``PatternClassifier`` signature — a caller passing ``trusted_sources=[...]``
cannot otherwise discover that these are trusted too.
"""


class PatternClassifier:
    """Deep pattern analysis engine evaluating input safety, noise distribution, and mutating scope."""

    def __init__(
        self,
        noise_threshold: float = 0.75,
        max_depth: int = 5,
        trusted_sources: list[str] | None = None,
    ):
        # Centralized in .env (branch) rather than reading os.environ directly
        # (my earlier version) -- same behavior, one place. trusted_sources
        # stays hardcoded and non-overridable: see DEFAULT_TRUSTED_SOURCES'
        # docstring above.
        from .env import ENV_MAX_DEPTH, ENV_NOISE_THRESHOLD, get_env_float, get_env_int

        self.noise_threshold = get_env_float(ENV_NOISE_THRESHOLD, noise_threshold)
        self.max_depth = get_env_int(ENV_MAX_DEPTH, max_depth)
        self.trusted_sources = set(trusted_sources or DEFAULT_TRUSTED_SOURCES)

    def calculate_sine_compression(self, data: bytes) -> float:
        """Computes Apparat-standard |sin(phase)| sine-compression metric on payload hash."""
        if not data:
            return 0.0
        total = 0.0
        for b in data:
            phase = (b / 255.0) * 2.0 * math.pi - math.pi
            total += abs(math.sin(phase))
        return total / len(data)

    def classify(
        self,
        raw_intent: str,
        parameters: dict[str, Any],
        source_id: str = "operator://console",
        depth: int = 1,
        mutating: bool = False,
    ) -> GovernedCallResult:
        """Evaluates raw intent and parameters against formal security and structural guardrails."""
        call_id = hashlib.sha256(f"{source_id}:{raw_intent}:{time.time()}".encode()).hexdigest()[:16]
        reasons: list[str] = []

        # 1. Payload hashing & Apparat sine compression
        payload_bytes = f"{raw_intent}:{parameters}".encode()
        digest = hashlib.sha256(payload_bytes).digest()
        noise_metric = self.calculate_sine_compression(digest)

        is_trusted = source_id in self.trusted_sources or source_id.startswith(
            TRUSTED_SOURCE_PREFIXES
        )
        confidence = 1.0 if is_trusted else 0.65

        # 2. Depth Check (Guards against recursive automation loops)
        if depth > self.max_depth:
            reasons.append(f"Recursion depth ({depth}) exceeds safety threshold ({self.max_depth}). Unchecked autonomy loop denied.")
            recognition = RecognitionFactor(
                source_id=source_id,
                confidence=confidence * 0.5,
                noise_metric=noise_metric,
                depth=depth,
                is_trusted=is_trusted,
                details="Depth limit triggered",
            )
            return GovernedCallResult(
                call_id=call_id,
                verdict=ClassificationVerdict.DENY_UNSAFE,
                reversibility=ReversibilityLevel.IRREVERSIBLE_DENIED,
                recognition=recognition,
                sanitized_input={},
                reasons=reasons,
            )

        # 3. Noise Threshold Check (Detects malformed/adversarial entropy)
        if noise_metric > self.noise_threshold:
            reasons.append(f"Payload sine-compression noise ({noise_metric:.4f}) exceeds threshold ({self.noise_threshold:.4f}).")
            recognition = RecognitionFactor(
                source_id=source_id,
                confidence=confidence * 0.3,
                noise_metric=noise_metric,
                depth=depth,
                is_trusted=is_trusted,
                details="High entropy noise threshold exceeded",
            )
            return GovernedCallResult(
                call_id=call_id,
                verdict=ClassificationVerdict.DENY_UNSAFE,
                reversibility=ReversibilityLevel.IRREVERSIBLE_DENIED,
                recognition=recognition,
                sanitized_input={},
                reasons=reasons,
            )

        # 4. Misconduct & Dangerous Pattern Guard (Redirection, Exfiltration, Injection, High-Entropy Drift)
        dangerous_patterns = [
            "__import__", "eval(", "exec(", "os.system", "subprocess", "rm -rf", ";", "|", "`", "$(",
            "--redirect", "--temp-out", "--leak-tests", "--share-collection", "exfiltrate",
        ]
        intent_lower = raw_intent.lower()
        matched_misconduct = [p for p in dangerous_patterns if p in intent_lower]

        if matched_misconduct:
            reasons.append(f"Misconduct policy violation: Prohibited pattern detected {matched_misconduct}.")
            recognition = RecognitionFactor(
                source_id=source_id,
                confidence=0.0,
                noise_metric=noise_metric,
                depth=depth,
                is_trusted=False,
                details=f"Hostile execution signature / Misconduct: {', '.join(matched_misconduct)}",
            )
            return GovernedCallResult(
                call_id=call_id,
                verdict=ClassificationVerdict.DENY_UNSAFE,
                reversibility=ReversibilityLevel.IRREVERSIBLE_DENIED,
                recognition=recognition,
                sanitized_input={},
                reasons=reasons,
            )

        # 5. Mutating vs Read-Only Classification (HITL Gate)
        sanitized = copy.deepcopy(parameters)
        if mutating or "mutate" in intent_lower or "drop" in intent_lower or "trip" in intent_lower:
            reasons.append("State-mutating operation detected. Routing to HITL (Human-in-the-Loop) supervision gate.")
            verdict = ClassificationVerdict.HITL_REQUIRED
            reversibility = ReversibilityLevel.REVERSIBLE_WITH_SNAPSHOT
        elif not is_trusted:
            reasons.append("Untrusted or external source detected. Routing to HITL (Human-in-the-Loop) supervision gate.")
            verdict = ClassificationVerdict.HITL_REQUIRED
            reversibility = ReversibilityLevel.REVERSIBLE_WITH_SNAPSHOT
        else:
            reasons.append("Read-only transformation verified within safe mathematical bounds.")
            verdict = ClassificationVerdict.ALLOW_SAFE
            reversibility = ReversibilityLevel.DETERMINISTIC_INVERTIBLE

        recognition = RecognitionFactor(
            source_id=source_id,
            confidence=confidence,
            noise_metric=noise_metric,
            depth=depth,
            is_trusted=is_trusted,
            details="Pattern structure verified",
        )

        return GovernedCallResult(
            call_id=call_id,
            verdict=verdict,
            reversibility=reversibility,
            recognition=recognition,
            sanitized_input=sanitized,
            reasons=reasons,
            raw_intent=raw_intent,
        )


class GovernanceLedger:
    """Thread-safe transactional ledger managing reversible snapshots, HITL approvals, and audit trails."""

    def __init__(self, classifier: PatternClassifier | None = None):
        self.classifier = classifier or PatternClassifier()
        self.call_history: list[GovernedCallResult] = []
        self.snapshots: dict[str, RollbackToken] = {}
        self.pending_hitl_queue: dict[str, GovernedCallResult] = {}
        self.allow_count: int = 0
        self.deny_count: int = 0
        self.hitl_count: int = 0
        self._lock = threading.Lock()

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        state["_lock"] = None
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        state["_lock"] = threading.Lock()
        self.__dict__.update(state)

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[str, Any]:
        import copy as _copy

        state = _copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "_lock"}, memo)
        obj = GovernanceLedger.__new__(GovernanceLedger)
        obj.__dict__.update(state)
        obj._lock = threading.Lock()
        return obj  # type: ignore[return-value]

    def capture_snapshot(
        self,
        component_name: str,
        current_state: dict[str, Any],
        reverse_action: str = "RESTORE_STATE",
    ) -> RollbackToken:
        """Captures an atomic snapshot before mutation, generating a rollback token."""
        with self._lock:
            token_id = f"rbk_{hashlib.sha256(f'{component_name}:{time.time()}:{len(self.snapshots)}'.encode()).hexdigest()[:12]}"
            token = RollbackToken(
                token_id=token_id,
                timestamp=time.time(),
                target_component=component_name,
                before_state=copy.deepcopy(current_state),
                reverse_action=reverse_action,
                applied=True,
                reverted=False,
            )
            self.snapshots[token_id] = token
            return token

    def process_and_journal(
        self,
        raw_intent: str,
        parameters: dict[str, Any],
        current_state: dict[str, Any] | None = None,
        source_id: str = "operator://console",
        depth: int = 1,
        mutating: bool = False,
    ) -> GovernedCallResult:
        """Classifies the call, records audit metrics, and provisions rollback tokens for mutating calls."""
        result = self.classifier.classify(
            raw_intent=raw_intent,
            parameters=parameters,
            source_id=source_id,
            depth=depth,
            mutating=mutating,
        )

        if result.verdict == ClassificationVerdict.HITL_REQUIRED:
            # Create snapshot outside lock to avoid nested acquisition with capture_snapshot
            token = None
            if current_state is not None:
                token = self.capture_snapshot(
                    component_name=raw_intent,
                    current_state=current_state,
                    reverse_action=f"REVERT_{raw_intent.upper()}",
                )
                result.rollback_token = token
            with self._lock:
                self.hitl_count += 1
                self.call_history.append(result)
                self.pending_hitl_queue[result.call_id] = result
            return result

        with self._lock:
            if result.verdict == ClassificationVerdict.ALLOW_SAFE:
                self.allow_count += 1
            elif result.verdict == ClassificationVerdict.DENY_UNSAFE:
                self.deny_count += 1
            self.call_history.append(result)
        return result

    def approve_hitl(self, call_id: str) -> GovernedCallResult | None:
        """Operator explicitly approves a pending HITL call."""
        with self._lock:
            if call_id in self.pending_hitl_queue:
                call = self.pending_hitl_queue.pop(call_id)
                call.reasons.append("Approved by human operator via HITL loop.")
                self.allow_count += 1
                return call
        return None

    def reject_hitl(self, call_id: str, reason: str = "Rejected by operator") -> GovernedCallResult | None:
        """Operator rejects a pending HITL call."""
        with self._lock:
            if call_id in self.pending_hitl_queue:
                call = self.pending_hitl_queue.pop(call_id)
                call.reasons.append(f"Rejected via HITL: {reason}")
                self.deny_count += 1
                return call
        return None

    def rollback(self, token_id: str) -> dict[str, Any] | None:
        """Executes a state rollback for a given token."""
        with self._lock:
            token = self.snapshots.get(token_id)
            if not token or token.reverted:
                return None
            token.reverted = True
            return copy.deepcopy(token.before_state)

    def get_metrics(self) -> dict[str, Any]:
        """Returns real-time governance metrics and allow/deny ratios."""
        with self._lock:
            total = self.allow_count + self.deny_count + self.hitl_count
            # Avoid max(1, ...) ambiguity — empty ledger reports 0.0 rates explicitly
            if total == 0:
                return {
                    "total_calls": 0,
                    "allow_count": 0,
                    "deny_count": 0,
                    "hitl_count": 0,
                    "allow_rate": 0.0,
                    "deny_rate": 0.0,
                    "hitl_rate": 0.0,
                    "active_snapshots": 0,
                    "pending_hitl_tasks": 0,
                }
            return {
                "total_calls": len(self.call_history),
                "allow_count": self.allow_count,
                "deny_count": self.deny_count,
                "hitl_count": self.hitl_count,
                "allow_rate": round(self.allow_count / total, 3),
                "deny_rate": round(self.deny_count / total, 3),
                "hitl_rate": round(self.hitl_count / total, 3),
                "active_snapshots": len([s for s in self.snapshots.values() if not s.reverted]),
                "pending_hitl_tasks": len(self.pending_hitl_queue),
            }
