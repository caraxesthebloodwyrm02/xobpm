"""Response structure, tone, and the scope gate that bounds them.

Style here is configurable but **not universal**. Tone, encouragement and
second-person voice apply only where they help someone build a habit — learning
to navigate a codebase, planning study, pacing work. They are actively harmful
on a security boundary, where warmth reads as reassurance and reassurance is the
last thing a reader needs before deciding whether a check can be relaxed.

So the gate is structural: :func:`render` classifies the topic first, and a
:data:`Scope.TECHNICAL` topic gets flat factual prose **regardless of the
configured style**. A caller cannot opt out, because a caller who could opt out
would eventually opt out on the wrong page.

The classification is deliberately conservative in one direction. A topic that
matches nothing known is :data:`Scope.TECHNICAL`, not personal-development —
unrecognised input gets the plainer treatment, never the warmer one. Deciding to
be encouraging about something you did not understand is the failure worth
designing against.

Tiers exist because a novice and an expert need different *amounts*, not
different *truths*. No tier changes a fact; tiers change how much scaffolding
surrounds it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class StyleError(ValueError):
    """A style configuration could not be honoured."""


class Tier(StrEnum):
    """How much scaffolding a learner wants. Never how true something is."""

    NOVICE = "novice"
    WORKING = "working"
    FLUENT = "fluent"


#: Order for comparison. A step marked ``fluent`` is hidden from a novice, but a
#: ``novice`` step is shown to everyone — scaffolding is additive downward.
_TIER_RANK: Final[dict[str, int]] = {"novice": 0, "working": 1, "fluent": 2}


class Tone(StrEnum):
    """Voice. Only ever applied inside :data:`Scope.PERSONAL_DEVELOPMENT`."""

    PLAIN = "plain"            # neutral, no second person
    COACH = "coach"            # direct address, forward-looking
    REFLECTIVE = "reflective"  # invites the reader to notice their own pattern


class Scope(StrEnum):
    """What kind of topic this is. Decides whether style may apply at all."""

    PERSONAL_DEVELOPMENT = "personal_development"
    TECHNICAL = "technical"


#: Topics where a configured tone is permitted. Kept explicit rather than
#: inferred: an allow-list that must be extended deliberately is the point, and
#: a regex broad enough to "just work" would silently swallow security prose.
PERSONAL_DEVELOPMENT_TOPICS: Final[frozenset[str]] = frozenset(
    {
        "habit",
        "habits",
        "focus",
        "learning",
        "study",
        "practice",
        "onboarding",
        "orientation",
        "pacing",
        "planning",
        "productivity",
        "routine",
        "workflow-habits",
        "note-taking",
        "review-cadence",
        "self-review",
        "time-management",
        "getting-started",
    }
)

# Words whose presence means the topic is technical no matter what else it
# mentions. "Building a habit of checking the security boundary" is a security
# topic first; the habit framing does not license encouraging prose about it.
#
# Every stem takes an optional plural/possessive suffix. A pattern matching
# `credential` but not `credentials` would have let "a daily routine for
# reviewing credentials" through as personal-development — caught by
# test_technical_override_beats_a_personal_development_signal, which is the
# reason that test names a plural.
_TECHNICAL_OVERRIDE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:secur\w*|secret|credential|password|token|auth\w*|permission|"
    r"boundar(?:y|ies)|sandbox|exploit|vulnerab\w*|mutation|rollback|payment|"
    r"privacy|complian\w*|polic(?:y|ies)|hook|subprocess|shell|inject\w*)s?\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class StyleConfig:
    """How a response should be shaped.

    Defaults are the conservative end of every axis: novice tier, plain tone,
    examples on, encouragement off. A learner turns things up; nothing turns
    itself up for them.
    """

    tier: Tier = Tier.NOVICE
    tone: Tone = Tone.PLAIN
    show_examples: bool = True
    show_why: bool = True
    encouragement: bool = False
    max_steps: int = 0  # 0 = no cap

    def __post_init__(self) -> None:
        if self.max_steps < 0:
            raise StyleError(f"max_steps must be >= 0, got {self.max_steps}")

    def allows(self, tier: Tier | str) -> bool:
        """Whether content marked ``tier`` is visible at this config's tier."""
        want = _TIER_RANK.get(str(tier))
        if want is None:
            raise StyleError(f"unknown tier {tier!r}; expected one of {list(_TIER_RANK)}")
        return want <= _TIER_RANK[self.tier.value]


def classify_scope(topic: str, *, tags: tuple[str, ...] = ()) -> Scope:
    """Decide whether a topic may receive styled prose.

    Technical override wins over any personal-development signal, and anything
    unrecognised falls to :data:`Scope.TECHNICAL`. Both defaults point the same
    way on purpose: the failure this function exists to prevent is warm prose
    wrapped around a security control.
    """
    haystack = f"{topic} {' '.join(tags)}".strip()
    if _TECHNICAL_OVERRIDE.search(haystack):
        return Scope.TECHNICAL

    words = {w for w in re.split(r"[^a-z0-9-]+", haystack.lower()) if w}
    if words & PERSONAL_DEVELOPMENT_TOPICS:
        return Scope.PERSONAL_DEVELOPMENT
    return Scope.TECHNICAL


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

_OPENERS: Final[dict[str, str]] = {
    "coach": "Here is where to start.",
    "reflective": "Before reading on, notice what you already expect here.",
}

_CLOSERS: Final[dict[str, str]] = {
    "coach": "Run it yourself before moving on — reading is not the same as knowing.",
    "reflective": "Compare what you found against what you expected.",
}


@dataclass(frozen=True, slots=True)
class Rendered:
    """A rendered block, plus the honest record of how it was treated."""

    body: str
    scope: Scope
    tone_applied: Tone
    tier: Tier
    suppressed: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "body": self.body,
            "scope": self.scope.value,
            "tone_applied": self.tone_applied.value,
            "tier": self.tier.value,
            "suppressed": self.suppressed,
        }
        if self.reason:
            out["reason"] = self.reason
        return out


def render(
    topic: str,
    body: str,
    config: StyleConfig | None = None,
    *,
    tags: tuple[str, ...] = (),
) -> Rendered:
    """Render ``body`` for ``topic``, applying style only where permitted.

    The returned :class:`Rendered` always reports the scope it decided and
    whether style was suppressed, so a caller can see the gate fire rather than
    wondering why their tone did not apply.
    """
    cfg = config or StyleConfig()
    scope = classify_scope(topic, tags=tags)

    if scope is not Scope.PERSONAL_DEVELOPMENT:
        # The gate. Configured tone is discarded, not softened.
        return Rendered(
            body=body.strip(),
            scope=scope,
            tone_applied=Tone.PLAIN,
            tier=cfg.tier,
            suppressed=cfg.tone is not Tone.PLAIN or cfg.encouragement,
            reason=(
                "topic is technical; tone and encouragement are not applied to "
                "technical content"
            )
            if (cfg.tone is not Tone.PLAIN or cfg.encouragement)
            else "",
        )

    parts: list[str] = []
    opener = _OPENERS.get(cfg.tone.value)
    if opener and cfg.encouragement:
        parts.append(opener)
    parts.append(body.strip())
    closer = _CLOSERS.get(cfg.tone.value)
    if closer and cfg.encouragement:
        parts.append(closer)

    return Rendered(
        body="\n\n".join(p for p in parts if p),
        scope=scope,
        tone_applied=cfg.tone,
        tier=cfg.tier,
    )
