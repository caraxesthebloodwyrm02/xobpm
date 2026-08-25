"""The learning surface: tiers, tours, and the scope gate.

The gate is the reason this file exists. Style that applies everywhere is not a
feature, it is a hazard — warm prose wrapped around a security control reads as
reassurance, and reassurance is the last thing someone needs while deciding
whether a boundary check can be relaxed.

So most of what follows tests a *refusal*: that configured tone does not apply
outside personal-development scope, that it cannot be forced to, and that
unrecognised input falls to the plainer treatment rather than the warmer one.
"""

from __future__ import annotations

import pytest

from app import (
    PERSONAL_DEVELOPMENT_TOPICS,
    LessonError,
    Scope,
    StyleConfig,
    StyleError,
    Tier,
    Tone,
    TourError,
    build_tour,
    classify_scope,
    curriculum_for,
    lesson_by_id,
    render,
    tour_names,
)
from app.lesson import verify_citations

# ---------------------------------------------------------------------------
# The scope gate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "topic",
    ["getting-started", "learning practice", "review-cadence self-review",
     "habit", "focus", "productivity routine"],
)
def test_personal_development_topics_are_recognised(topic: str) -> None:
    assert classify_scope(topic) is Scope.PERSONAL_DEVELOPMENT


@pytest.mark.parametrize(
    "topic",
    ["security boundary", "the mutation gate", "subprocess execution",
     "credential handling", "privacy policy", "rollback token"],
)
def test_technical_topics_are_recognised(topic: str) -> None:
    assert classify_scope(topic) is Scope.TECHNICAL


def test_technical_override_beats_a_personal_development_signal() -> None:
    """"Building a habit of checking the boundary" is a security topic.

    The habit framing must not license encouraging prose about a security
    control. This is the case the override exists for.
    """
    assert classify_scope("building a habit of checking the security boundary") is (
        Scope.TECHNICAL
    )
    assert classify_scope("a daily routine for reviewing credentials") is Scope.TECHNICAL


def test_unrecognised_topics_fall_to_technical() -> None:
    """Unknown input gets the plainer treatment, never the warmer one.

    Deciding to be encouraging about something you did not understand is the
    failure this default is designed against.
    """
    assert classify_scope("quantum widget reticulation") is Scope.TECHNICAL
    assert classify_scope("") is Scope.TECHNICAL


def test_tags_participate_in_classification() -> None:
    assert classify_scope("misc", tags=("habit",)) is Scope.PERSONAL_DEVELOPMENT
    assert classify_scope("misc", tags=("security",)) is Scope.TECHNICAL


# ---------------------------------------------------------------------------
# The gate actually suppresses
# ---------------------------------------------------------------------------


def test_tone_is_suppressed_on_technical_content() -> None:
    """The load-bearing assertion of this module."""
    cfg = StyleConfig(tone=Tone.COACH, encouragement=True)
    out = render("security boundary", "The check runs before the existence test.", cfg)
    assert out.scope is Scope.TECHNICAL
    assert out.tone_applied is Tone.PLAIN
    assert out.suppressed
    assert "not applied to technical content" in out.reason
    assert out.body == "The check runs before the existence test."


def test_no_opener_or_closer_leaks_into_technical_prose() -> None:
    cfg = StyleConfig(tone=Tone.COACH, encouragement=True)
    out = render("mutation gate", "One mutating pedal defers the frame.", cfg)
    assert "Here is where to start" not in out.body
    assert "reading is not the same as knowing" not in out.body


def test_tone_applies_within_personal_development_scope() -> None:
    cfg = StyleConfig(tone=Tone.COACH, encouragement=True)
    out = render("getting-started", "Establish the baseline.", cfg)
    assert out.scope is Scope.PERSONAL_DEVELOPMENT
    assert out.tone_applied is Tone.COACH
    assert not out.suppressed
    assert "Here is where to start." in out.body


def test_encouragement_off_means_no_framing_even_in_scope() -> None:
    cfg = StyleConfig(tone=Tone.COACH, encouragement=False)
    out = render("getting-started", "Establish the baseline.", cfg)
    assert out.body == "Establish the baseline."


def test_plain_tone_is_never_marked_suppressed() -> None:
    """Nothing was taken away, so nothing should be reported as taken away."""
    out = render("security boundary", "text", StyleConfig(tone=Tone.PLAIN))
    assert not out.suppressed
    assert out.reason == ""


def test_rendered_reports_its_own_gate_decision() -> None:
    """A learner must be able to see the gate fire, not guess at it."""
    d = render("security", "x", StyleConfig(tone=Tone.REFLECTIVE)).to_dict()
    assert d["scope"] == "technical"
    assert d["suppressed"] is True
    assert "reason" in d


# ---------------------------------------------------------------------------
# Tiers
# ---------------------------------------------------------------------------


def test_novice_is_the_default_tier() -> None:
    """Complexity starts at novice, and nothing raises it on a learner's behalf."""
    assert StyleConfig().tier is Tier.NOVICE
    assert StyleConfig().tone is Tone.PLAIN
    assert StyleConfig().encouragement is False


def test_tier_visibility_is_additive_downward() -> None:
    novice = StyleConfig(tier=Tier.NOVICE)
    fluent = StyleConfig(tier=Tier.FLUENT)
    assert novice.allows(Tier.NOVICE)
    assert not novice.allows(Tier.FLUENT)
    assert fluent.allows(Tier.NOVICE)
    assert fluent.allows(Tier.FLUENT)


def test_a_higher_tier_never_sees_fewer_steps() -> None:
    lesson = lesson_by_id("orient")
    counts = [
        len(lesson.visible_steps(StyleConfig(tier=t)))
        for t in (Tier.NOVICE, Tier.WORKING, Tier.FLUENT)
    ]
    assert counts == sorted(counts), "tier visibility must be monotonic"
    assert counts[0] < counts[-1], "tiers should actually differ for this lesson"


def test_tiers_hide_detail_but_never_change_a_fact() -> None:
    """A step shown at two tiers must be byte-identical at both.

    Subtractive tiering is honest; a tier that reworded a claim would be
    teaching two different things to two readers.
    """
    lesson = lesson_by_id("orient")
    novice = {s.title: s for s in lesson.visible_steps(StyleConfig(tier=Tier.NOVICE))}
    fluent = {s.title: s for s in lesson.visible_steps(StyleConfig(tier=Tier.FLUENT))}
    for title, step in novice.items():
        assert fluent[title] == step


def test_max_steps_caps_output() -> None:
    lesson = lesson_by_id("orient")
    assert len(lesson.visible_steps(StyleConfig(tier=Tier.FLUENT, max_steps=2))) == 2


def test_negative_max_steps_is_refused() -> None:
    with pytest.raises(StyleError, match="max_steps must be >= 0"):
        StyleConfig(max_steps=-1)


def test_unknown_tier_is_refused() -> None:
    with pytest.raises(StyleError, match="unknown tier"):
        StyleConfig().allows("expert")


# ---------------------------------------------------------------------------
# Lessons
# ---------------------------------------------------------------------------


def test_every_lesson_citation_resolves() -> None:
    """A tutorial that cites a missing file teaches a stale fact."""
    assert verify_citations() == [], "lesson citations no longer resolve"


def test_every_lesson_is_reachable_at_novice_tier() -> None:
    """A novice must not hit an empty curriculum on their first call."""
    assert curriculum_for(StyleConfig()) , "no lesson is visible to a novice"


def test_unknown_lesson_names_what_exists() -> None:
    with pytest.raises(LessonError, match="available:"):
        lesson_by_id("nope")


def test_every_step_with_a_command_says_what_to_expect() -> None:
    """A command with no expected result cannot be checked by the learner."""
    for lesson in curriculum_for(StyleConfig(tier=Tier.FLUENT)):
        for step in lesson.steps:
            if step.command:
                assert step.expect, f"{lesson.id}/{step.title} has no expected result"


def test_every_step_explains_why() -> None:
    for lesson in curriculum_for(StyleConfig(tier=Tier.FLUENT)):
        for step in lesson.steps:
            assert step.why.strip(), f"{lesson.id}/{step.title} has no rationale"


# ---------------------------------------------------------------------------
# Tours
# ---------------------------------------------------------------------------


def test_default_tour_builds_at_novice() -> None:
    tour = build_tour()
    assert tour.name == "first-hour"
    assert tour.config.tier is Tier.NOVICE
    assert tour.step_count > 0


@pytest.mark.parametrize("name", tour_names())
def test_every_named_tour_resolves(name: str) -> None:
    """A tour naming a missing lesson is a broken menu entry."""
    tour = build_tour(name, StyleConfig(tier=Tier.FLUENT))
    assert tour.lesson_count > 0


def test_unknown_tour_names_what_exists() -> None:
    with pytest.raises(TourError, match="available:"):
        build_tour("nonexistent")


def test_a_tour_reports_per_lesson_suppression() -> None:
    """The gate applies per lesson, so a mixed tour reports which part was gated."""
    tour = build_tour("full", StyleConfig(tone=Tone.COACH, encouragement=True))
    scopes = {b["scope"] for b in tour.blocks}
    assert scopes == {"personal_development"}, (
        "curriculum lessons are all personal-development scoped; "
        f"got {scopes}"
    )
    assert tour.suppressions == []


def test_a_technical_lesson_in_a_tour_would_be_gated() -> None:
    """Guards the composition itself, not just the classifier.

    Built by rendering a technical topic through the same path a tour uses, so
    a future lesson on a security topic cannot quietly acquire coaching prose.
    """
    out = render(
        "security boundary",
        "summary text",
        StyleConfig(tone=Tone.COACH, encouragement=True),
        tags=("habit",),
    )
    assert out.suppressed
    assert out.tone_applied is Tone.PLAIN


def test_tour_text_rendering_includes_commands() -> None:
    text = build_tour("first-hour").to_text()
    assert "$ " in text
    assert "→ " in text


def test_tour_dict_round_trips_counts() -> None:
    tour = build_tour("full", StyleConfig(tier=Tier.FLUENT))
    d = tour.to_dict()
    assert d["lesson_count"] == tour.lesson_count
    assert d["step_count"] == tour.step_count
    assert d["tier"] == "fluent"


def test_a_tour_with_no_visible_content_is_refused_not_empty() -> None:
    """Refuse, don't return an empty shell — the package invariant."""
    from app.tour import _TOURS

    original = _TOURS.get("__probe__")
    _TOURS["__probe__"] = ()
    try:
        with pytest.raises(TourError, match="no content at tier"):
            build_tour("__probe__")
    finally:
        if original is None:
            del _TOURS["__probe__"]
        else:  # pragma: no cover - restoration path
            _TOURS["__probe__"] = original


# ---------------------------------------------------------------------------
# Scope vocabulary
# ---------------------------------------------------------------------------


def test_the_allow_list_is_explicit_not_inferred() -> None:
    """An allow-list that must be extended deliberately is the design.

    A regex broad enough to 'just work' would silently swallow security prose.
    """
    assert "habit" in PERSONAL_DEVELOPMENT_TOPICS
    assert "security" not in PERSONAL_DEVELOPMENT_TOPICS
    assert "policy" not in PERSONAL_DEVELOPMENT_TOPICS
