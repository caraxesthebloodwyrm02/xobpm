"""app — tailored codebase exploration in a configurable learning style.

The final layer. L0 gave the harness, L1 the customization, L2 the code, L3 the
parameterization, L4 the signature. This is where all of it points: a person
sitting in front of an unfamiliar codebase, asking where to start.

It is built out of the layers below rather than beside them. A *lesson* is a
:class:`~xobpm.knob.Knob`-shaped thing — named, typed, ranged — and a
*curriculum* resolves like a board: declare what you want, get frames back. The
measurement layer supplies the facts a lesson cites, so no explanation here
asserts a number that was not measured.

Two rules define the surface, and both are enforced rather than described:

* **Complexity starts at novice.** :data:`~app.style.Tier.NOVICE` is the default
  everywhere. A learner opts into more, and nothing raises the tier on their
  behalf.
* **Style is scope-gated.** Tone, voice and encouragement apply *only* to
  personal-development and productivity topics. Ask about a security boundary
  and the prose goes flat and factual no matter what style is configured — see
  :mod:`app.style`. This is a guard, not a guideline.
"""

from __future__ import annotations

from .lesson import Lesson, LessonError, Step, curriculum_for, lesson_by_id
from .style import (
    PERSONAL_DEVELOPMENT_TOPICS,
    Scope,
    StyleConfig,
    StyleError,
    Tier,
    Tone,
    classify_scope,
    render,
)
from .tour import Tour, TourError, build_tour, tour_names

__all__ = [
    "PERSONAL_DEVELOPMENT_TOPICS",
    "Lesson",
    "LessonError",
    "Scope",
    "Step",
    "StyleConfig",
    "StyleError",
    "Tier",
    "Tone",
    "Tour",
    "TourError",
    "build_tour",
    "classify_scope",
    "curriculum_for",
    "lesson_by_id",
    "render",
    "tour_names",
]
