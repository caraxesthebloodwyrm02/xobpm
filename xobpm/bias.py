# Bias definitions for candidate ranking
"""
This module provides simple bias functions used by the synthesis engine to
*push* promising candidates forward and *halt* undesirable ones.
The design is intentionally lightweight – it only depends on the stdlib and
the existing `SynthesisWeights` dataclass.
"""

from __future__ import annotations

from dataclasses import dataclass

# --------------------------------------------------------------------------
# Core bias functions
# --------------------------------------------------------------------------

def push_bias(score: float, factor: float = 1.2) -> float:
    """Increase a candidate's score by a multiplicative *push* factor.

    The function is used when a heuristic decides a candidate should be
    prioritized (e.g. user‑directed intent). ``factor`` > 1 amplifies the score.
    """
    return score * factor


def halt_bias(score: float, penalty: float = -0.5) -> float:
    """Decrease a candidate's score by adding a negative *halt* penalty.

    ``penalty`` is added to the score; typical values are negative so the
    resulting score drops, potentially moving the candidate out of the fast‑
    path region.
    """
    return score + penalty


# --------------------------------------------------------------------------
# Balance criterion
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class BalanceResult:
    """Result of evaluating the balance between push and halt biases.

    ``balanced`` is ``True`` when the adjusted score stays within an acceptable
    window (default ±10% of the original score). ``adjusted`` holds the new
    score after applying the chosen bias.
    """

    original: float
    adjusted: float
    balanced: bool


def balance_criterion(
    original_score: float,
    *,
    push_factor: float = 1.2,
    halt_penalty: float = -0.5,
    tolerance: float = 0.10,
) -> BalanceResult:
    """Apply push and halt biases and decide which one keeps the score balanced.

    The algorithm:
    1. Compute a *pushed* score using ``push_bias``.
    2. Compute a *halted* score using ``halt_bias``.
    3. Choose the bias whose result deviates **least** from the original score
       within ``tolerance`` (percentage of the original).
    4. Return a ``BalanceResult`` capturing the decision.
    """
    pushed = push_bias(original_score, factor=push_factor)
    halted = halt_bias(original_score, penalty=halt_penalty)
    # Compute absolute percentage deviations
    dev_push = abs(pushed - original_score) / (original_score or 1.0)
    dev_halt = abs(halted - original_score) / (original_score or 1.0)
    if dev_push <= tolerance and dev_push <= dev_halt:
        return BalanceResult(original=original_score, adjusted=pushed, balanced=True)
    if dev_halt <= tolerance:
        return BalanceResult(original=original_score, adjusted=halted, balanced=True)
    # Neither bias respects tolerance – pick the smaller deviation
    chosen = pushed if dev_push < dev_halt else halted
    return BalanceResult(original=original_score, adjusted=chosen, balanced=False)
