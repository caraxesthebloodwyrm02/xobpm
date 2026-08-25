"""Tours: a curriculum, rendered through the style gate.

A :class:`Tour` is what a learner actually receives — lessons selected for their
tier, each block passed through :func:`app.style.render` so the scope gate
applies per lesson rather than once for the whole tour. That granularity
matters: a tour can legitimately mix a habit-forming lesson with a security one,
and only the first should get warm prose.

The tour reports its own gate decisions in ``suppressions``. A learner who
configured a coaching tone and got flat prose on one section can see exactly
which section and why, rather than concluding the setting is broken.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from .lesson import LessonError, lesson_by_id
from .style import Rendered, StyleConfig, render


class TourError(ValueError):
    """A tour could not be assembled."""


#: Named tours. Each is an ordered list of lesson ids.
_TOURS: Final[dict[str, tuple[str, ...]]] = {
    "first-hour": ("orient",),
    "habits": ("measure", "verify"),
    "full": ("orient", "measure", "verify"),
}


def tour_names() -> tuple[str, ...]:
    return tuple(sorted(_TOURS))


@dataclass(slots=True)
class Tour:
    """A rendered walkthrough, plus the record of how it was treated."""

    name: str
    config: StyleConfig
    blocks: list[dict[str, object]] = field(default_factory=list)
    suppressions: list[str] = field(default_factory=list)

    @property
    def lesson_count(self) -> int:
        return len(self.blocks)

    @property
    def step_count(self) -> int:
        return sum(len(b.get("steps", [])) for b in self.blocks)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, object]:
        return {
            "tour": self.name,
            "tier": self.config.tier.value,
            "tone_requested": self.config.tone.value,
            "lessons": self.blocks,
            "lesson_count": self.lesson_count,
            "step_count": self.step_count,
            "suppressions": self.suppressions,
        }

    def to_text(self) -> str:
        """Plain-text rendering, for a terminal."""
        out: list[str] = [f"  {self.name}  ·  tier {self.config.tier.value}", ""]
        for i, block in enumerate(self.blocks, start=1):
            out.append(f"  {i}. {block['title']}")
            out.append(f"     {block['summary']}")
            steps = block.get("steps", [])
            for j, step in enumerate(steps, start=1):  # type: ignore[arg-type]
                out.append(f"       {i}.{j}  {step['title']}")
                if step.get("command"):
                    out.append(f"             $ {step['command']}")
                if step.get("expect"):
                    out.append(f"             → {step['expect']}")
            out.append("")
        if self.suppressions:
            out.append("  style suppressed:")
            out += [f"    - {s}" for s in self.suppressions]
            out.append("")
        return "\n".join(out)


def build_tour(name: str = "first-hour", config: StyleConfig | None = None) -> Tour:
    """Assemble a named tour at the given style config.

    Defaults are novice tier and the shortest tour, because the person most
    likely to call this with no arguments is the person who has just arrived.
    """
    cfg = config or StyleConfig()
    ids = _TOURS.get(name)
    if ids is None:
        raise TourError(f"unknown tour {name!r}; available: {', '.join(tour_names())}")

    tour = Tour(name=name, config=cfg)
    for lesson_id in ids:
        try:
            lesson = lesson_by_id(lesson_id)
        except LessonError as exc:  # pragma: no cover - guarded by test_tours_resolve
            raise TourError(f"tour {name!r} names a missing lesson: {exc}") from exc

        steps = lesson.visible_steps(cfg)
        if not steps:
            continue

        rendered: Rendered = render(lesson.topic, lesson.summary, cfg, tags=lesson.tags)
        block = lesson.to_dict(cfg)
        block["summary"] = rendered.body
        block["scope"] = rendered.scope.value
        block["tone_applied"] = rendered.tone_applied.value
        tour.blocks.append(block)

        if rendered.suppressed:
            tour.suppressions.append(f"{lesson.id}: {rendered.reason}")

    if not tour.blocks:
        raise TourError(
            f"tour {name!r} has no content at tier {cfg.tier.value}; "
            "every lesson in it requires a higher tier"
        )
    return tour
