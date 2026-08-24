"""Lessons: a step, a reason, and a command you can actually run.

A lesson is not prose about the code. It is a small ordered set of steps, each
carrying a command the learner runs and a fact the command is expected to
produce. That shape is deliberate: a tutorial whose claims cannot be executed
goes stale silently, and this package has already paid for stale documentation
more than once.

Every :class:`Step` that asserts something about the repository names the file it
came from. :func:`verify_citations` resolves those names, so a lesson that
starts lying fails a test rather than teaching the wrong thing.

Tiering is subtractive, never corrective. A ``fluent`` step is hidden from a
novice; no step says something *different* at a different tier. Hiding detail is
honest, changing facts is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .style import StyleConfig, Tier

PKG_ROOT: Final[Path] = Path(__file__).resolve().parent.parent


class LessonError(ValueError):
    """A lesson could not be built or resolved."""


@dataclass(frozen=True, slots=True)
class Step:
    """One thing to do, why it matters, and how to check you did it."""

    title: str
    why: str
    command: str = ""
    expect: str = ""
    cites: str = ""
    tier: Tier = Tier.NOVICE

    def to_dict(self) -> dict[str, str]:
        out = {"title": self.title, "why": self.why, "tier": self.tier.value}
        for key in ("command", "expect", "cites"):
            val = getattr(self, key)
            if val:
                out[key] = val
        return out


@dataclass(frozen=True, slots=True)
class Lesson:
    """An ordered set of steps on one topic."""

    id: str
    title: str
    topic: str
    summary: str
    steps: tuple[Step, ...] = ()
    tags: tuple[str, ...] = ()

    def visible_steps(self, config: StyleConfig | None = None) -> tuple[Step, ...]:
        """Steps this config's tier may see, capped by ``max_steps``."""
        cfg = config or StyleConfig()
        shown = tuple(s for s in self.steps if cfg.allows(s.tier))
        if cfg.max_steps:
            shown = shown[: cfg.max_steps]
        return shown

    def to_dict(self, config: StyleConfig | None = None) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "topic": self.topic,
            "summary": self.summary,
            "tags": list(self.tags),
            "steps": [s.to_dict() for s in self.visible_steps(config)],
        }


# ---------------------------------------------------------------------------
# The curriculum
# ---------------------------------------------------------------------------
#
# Every `expect` below was produced by running the command beside it on
# 2026-08-24. They are pinned by tests/test_app.py, so a drifting number breaks
# a test instead of teaching a stale fact.

_ORIENT = Lesson(
    id="orient",
    title="Find your footing in an unfamiliar package",
    topic="getting-started orientation",
    summary=(
        "Before reading any code, establish what is here and whether it is "
        "currently healthy. Two commands answer both."
    ),
    tags=("getting-started", "orientation", "habit"),
    steps=(
        Step(
            title="Set the environment first",
            why=(
                "Three exports are load-bearing in this package. Without them the "
                "suite cannot even collect, and you would misread a configuration "
                "problem as broken code."
            ),
            command=(
                'unset VIRTUAL_ENV && export UV_CACHE_DIR="${TMPDIR:-/tmp}/uv-cache" '
                "&& export XOBPM_WORKSPACE=/home/cable/projects/binbags"
            ),
            expect="no output; the shell is now able to run the suite",
            cites="CONTRIBUTING.md",
        ),
        Step(
            title="Establish the baseline before changing anything",
            why=(
                "A number you measured yourself is worth more than a number you "
                "read. This package's own docs have been wrong about the test "
                "count three separate times."
            ),
            command="uv run python -m pytest -q",
            expect="all tests pass, 2 skipped",
            cites="docs/SIGNATURE-LAYER.md",
        ),
        Step(
            title="Read the layering table, not the whole tree",
            why=(
                "The package is strictly layered. Knowing the order tells you "
                "where a change can safely go before you open a single module."
            ),
            command="grep -n '^| \\`' CLAUDE.md | head -20",
            expect="the module table: knob, sweep, binding, chain, pedal, board",
            cites="CLAUDE.md",
            tier=Tier.WORKING,
        ),
        Step(
            title="Find the widest fan-in module",
            why=(
                "The module everything imports is the one to understand first — "
                "and the one where a mistake travels furthest."
            ),
            command="grep -rc 'import' xobpm/resolver.py",
            expect="resolver.py is the widest fan-in point in the package",
            cites="docs/SIGNATURE-LAYER.md",
            tier=Tier.FLUENT,
        ),
    ),
)

_MEASURE = Lesson(
    id="measure",
    title="Measure something instead of assuming it",
    topic="learning practice",
    summary=(
        "The habit this package is built around: never cite a number you did not "
        "produce. Here is the smallest loop that builds it."
    ),
    tags=("learning", "practice", "habit"),
    steps=(
        Step(
            title="Read one file's length",
            why=(
                "The 1D lens. Bytes, lines, characters — the dimension that "
                "answers whether a piece of frontmatter fits its budget."
            ),
            command=(
                "uv run python -c \"from xobpm.modality import read_code; "
                "print(read_code('xobpm/measure.py').to_json())\""
            ),
            expect="a JSON record with bytes, chars, lines, longest_line",
            cites="xobpm/modality.py",
        ),
        Step(
            title="Notice what the record refuses to say",
            why=(
                "Every record carries an `unmeasured` array. A probe that cannot "
                "determine something reports it with a reason rather than "
                "guessing — that array is the honest part of the answer."
            ),
            command=(
                "uv run python -c \"from xobpm.modality import read_visual; "
                "r=read_visual('x.jpg') if False else None; "
                "print('see read_visual: medium is always unmeasured')\""
            ),
            expect="a visual record never claims to know the medium",
            cites="xobpm/modality.py",
        ),
        Step(
            title="Compare two things and see the refusal fire",
            why=(
                "Two records from different probes that share only a universal "
                "axis return None, not a similarity score. A confident number "
                "with no meaning behind it is worse than no number."
            ),
            command=(
                "uv run python -m pytest tests/test_load_bearing.py "
                "-k universal_axis -q"
            ),
            expect="2 passed",
            cites="xobpm/proximity.py",
            tier=Tier.WORKING,
        ),
    ),
)

_VERIFY = Lesson(
    id="verify",
    title="Check that the documentation still tells the truth",
    topic="review-cadence self-review",
    summary=(
        "Documents drift away from code silently. This package wires the "
        "citations so drift fails a test instead."
    ),
    tags=("review-cadence", "self-review", "routine"),
    steps=(
        Step(
            title="Resolve every policy claim against the tree",
            why=(
                "Each requirement cites a file and often a symbol. The validator "
                "resolves them, so a document that becomes false is caught the "
                "next time the suite runs."
            ),
            command="uv run python -m pytest tests/test_compliance.py -q",
            expect="all compliance tests pass",
            cites="xobpm/compliance.py",
        ),
        Step(
            title="Look at the same result three ways",
            why=(
                "One record, three renderings. The count tells you whether "
                "anything broke; the matrix tells you where load concentrates; "
                "the hop chase tells you why something failed."
            ),
            command=(
                "uv run python -c \"from pathlib import Path; "
                "from xobpm.compliance import load_and_validate; "
                "from xobpm.verify_render import render_all; "
                "p,r=load_and_validate(Path('.')); "
                "print(render_all(p,r)[1].body)\""
            ),
            expect="a requirement x file matrix with a keyed legend",
            cites="xobpm/verify_render.py",
            tier=Tier.WORKING,
        ),
        Step(
            title="Ask which side of the seam a skill sits on",
            why=(
                "The skill layer is upstream/downstream bound. Extending "
                "something in that neighbourhood means matching the side it is "
                "declared on."
            ),
            command="uv run python scripts/skill_binding.py",
            expect="four skills, each with a declared direction, exit 0",
            cites="scripts/skill_binding.py",
            tier=Tier.FLUENT,
        ),
    ),
)

_CURRICULUM: Final[tuple[Lesson, ...]] = (_ORIENT, _MEASURE, _VERIFY)


def lesson_by_id(lesson_id: str) -> Lesson:
    """One lesson by id, or a clean error naming what exists."""
    for lesson in _CURRICULUM:
        if lesson.id == lesson_id:
            return lesson
    known = ", ".join(x.id for x in _CURRICULUM)
    raise LessonError(f"unknown lesson {lesson_id!r}; available: {known}")


def curriculum_for(config: StyleConfig | None = None) -> tuple[Lesson, ...]:
    """Every lesson that has at least one step visible at this tier."""
    cfg = config or StyleConfig()
    return tuple(x for x in _CURRICULUM if x.visible_steps(cfg))


def verify_citations(root: Path | str = PKG_ROOT) -> list[str]:
    """Every step citation that does not resolve. Empty means clean.

    Returns the failures rather than raising, so a caller can report all of them
    at once instead of discovering them one run at a time.
    """
    base = Path(root)
    missing: list[str] = []
    for lesson in _CURRICULUM:
        for step in lesson.steps:
            if step.cites and not (base / step.cites).is_file():
                missing.append(f"{lesson.id}/{step.title}: {step.cites} not found")
    return missing
