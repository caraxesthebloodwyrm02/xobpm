"""Three renderings of one verification record, one per dimension.

The same compliance check, shown three ways. Not three checks — one
:class:`~xobpm.measure.Record` rendered through three lenses, so the variants
*cannot* disagree with each other. Anything else would be three opinions
pretending to be three views.

    X — length   flat counts. How much, how many, how far from clean.
    Y — range    a matrix. Which requirement covers which file.
    Z — depth    the chase. Requirement → claim → file → symbol, hop by hop.

Which one is right depends on the question, and the question is the operator's:

* Reviewing a diff — **X**. One line, did anything break.
* Deciding where coverage is thin — **Y**. The matrix shows clustering and holes
  that a count cannot.
* Chasing one failure to ground — **Z**. The hop path is the only view that
  shows *why* a claim did not resolve.

They are meant to be cycled through and compared, not ranked once. A renderer
that silently picked for you would be making an editorial judgement about your
question, which it is not in a position to make.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from .compliance import Policy, Posture
from .measure import Record

Variant = Literal["length", "range", "depth"]

VARIANTS: Final[tuple[str, ...]] = ("length", "range", "depth")

#: Status glyphs. ASCII by default — a terminal that cannot render a box glyph
#: should still produce a readable report, and CI logs frequently cannot.
_OK: Final[str] = "."
_FAIL: Final[str] = "X"
_GAP: Final[str] = "?"
_NONE: Final[str] = " "


class RenderError(ValueError):
    """An unknown variant was requested."""


@dataclass(frozen=True, slots=True)
class VariantReport:
    """One rendering, plus what it is good for.

    ``best_for`` travels with the output on purpose. A reader comparing three
    renderings needs to know what each is *claiming to be good at*, or the
    comparison collapses into a preference about formatting.
    """

    variant: str
    dimension: int
    title: str
    best_for: str
    body: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "variant": self.variant,
            "dimension": self.dimension,
            "title": self.title,
            "best_for": self.best_for,
            "body": self.body,
        }


def _failures_by_requirement(record: Record) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for item in record.items:
        out.setdefault(str(item.get("requirement", "?")), []).append(item)
    return out


# ---------------------------------------------------------------------------
# X — length (1D)
# ---------------------------------------------------------------------------


def render_length(policy: Policy, record: Record) -> VariantReport:
    """Flat counts. The smallest honest summary."""
    v = record.values
    checked = int(v.get("claims_checked", 0))
    failed = int(v.get("claims_failed", 0))
    passed = checked - failed
    gaps = len(record.unmeasured)

    lines = [
        f"policy        {policy.package} / {policy.schema_version}",
        f"licence       {policy.license_id}",
        f"requirements  {v.get('requirements', 0)}",
        f"documents     {v.get('documents', 0)}",
        f"claims        {checked} checked   {passed} pass   {failed} fail",
        f"unmeasured    {gaps}" + ("  (recorded gaps, not failures)" if gaps else ""),
        f"acknowledged  {v.get('acknowledged', False)}",
        f"exit          {record.exit_code}",
    ]
    if failed:
        lines.append("")
        lines.append("first failure:")
        first = record.items[0]
        lines.append(f"  {first.get('requirement')}: {first.get('reason')}")

    return VariantReport(
        variant="length",
        dimension=1,
        title="X · counts",
        best_for="reviewing a diff — one glance, did anything break",
        body="\n".join(lines),
    )


# ---------------------------------------------------------------------------
# Y — range (2D)
# ---------------------------------------------------------------------------


def render_range(policy: Policy, record: Record) -> VariantReport:
    """A requirement × file matrix. Shows coverage clustering and holes."""
    files: list[str] = []
    for req in policy.requirements:
        for claim in req.claims:
            if claim.file not in files:
                files.append(claim.file)
    files.sort()

    failures = _failures_by_requirement(record)
    width = max((len(r.id) for r in policy.requirements), default=8)

    # Columns are numbered and keyed below rather than printed vertically.
    # Stacked character headers were tried first and are unreadable at this
    # width — thirty rows of single letters obscure exactly the shape the
    # matrix exists to show.
    head: list[str] = [
        " " * (width + 2) + " ".join(f"{i:>2}" for i in range(1, len(files) + 1))
    ]

    rows: list[str] = []
    for req in policy.requirements:
        cited = {c.file for c in req.claims}
        failed_files = {
            f.get("reason", "").split(": ")[-1] for f in failures.get(req.id, [])
        }
        cells = []
        for f in files:
            if f not in cited:
                cells.append(_NONE)
            elif req.posture is Posture.ABSENT:
                cells.append(_GAP)
            elif any(f in ff for ff in failed_files):
                cells.append(_FAIL)
            else:
                cells.append(_OK)
        rows.append(f"{req.id:<{width}}  " + " ".join(f"{c:>2}" for c in cells))

    legend = (
        f"  {_OK} claim resolves    {_FAIL} claim failed    "
        f"{_GAP} recorded gap    {_NONE} not cited"
    )
    key = ["", "columns:"]
    key += [f"  {i:>2}  {f}" for i, f in enumerate(files, start=1)]
    body = "\n".join([*head, *rows, "", legend, *key])

    return VariantReport(
        variant="range",
        dimension=2,
        title="Y · requirement × file",
        best_for="finding thin coverage — clustering and holes a count cannot show",
        body=body,
    )


# ---------------------------------------------------------------------------
# Z — depth (3D)
# ---------------------------------------------------------------------------


def render_depth(policy: Policy, record: Record) -> VariantReport:
    """The chase: requirement → claim → file → symbol, hop by hop.

    The only variant that shows *why* something did not resolve, which is why it
    is the one to reach for when a claim fails.
    """
    failures = _failures_by_requirement(record)
    lines: list[str] = []

    for req in policy.requirements:
        failed = failures.get(req.id, [])
        mark = _GAP if req.posture is Posture.ABSENT else (_FAIL if failed else _OK)
        lines.append(f"{mark} {req.id}  [{req.posture.value}/lane {req.lane.value}]")
        lines.append(f"    hop 1  statement   {req.statement[:66]}")

        if req.posture is Posture.ABSENT:
            reason = next(
                (u.split(": ", 1)[1] for u in record.unmeasured if u.startswith(req.id)),
                "recorded as a known gap",
            )
            lines.append(f"    hop 2  gap         {reason}")
            lines.append("")
            continue

        for i, claim in enumerate(req.claims, start=2):
            lines.append(f"    hop {i}  claim       {claim.text}")
            lines.append(f"           └─ file    {claim.file}")
            if claim.symbol:
                lines.append(f"           └─ symbol  {claim.symbol}")
            if claim.pattern:
                lines.append(f"           └─ pattern {claim.pattern}")
            hit = next((f for f in failed if f.get("claim") == claim.text), None)
            if hit:
                lines.append(f"           └─ FAILED  {hit.get('reason')}")
        lines.append(f"    verdict on violation  {req.verdict_on_violation.value}")
        lines.append(f"    reversibility         {req.reversibility.value}")
        lines.append("")

    return VariantReport(
        variant="depth",
        dimension=3,
        title="Z · the chase",
        best_for="chasing one failure to ground — the only view that shows why",
        body="\n".join(lines).rstrip(),
    )


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

_RENDERERS: Final[dict[str, Any]] = {
    "length": render_length,
    "range": render_range,
    "depth": render_depth,
}


def render(policy: Policy, record: Record, variant: str) -> VariantReport:
    """Render one variant by name."""
    fn = _RENDERERS.get(variant)
    if fn is None:
        raise RenderError(
            f"unknown variant {variant!r}; expected one of {', '.join(VARIANTS)}"
        )
    return fn(policy, record)


def render_all(policy: Policy, record: Record) -> list[VariantReport]:
    """All three variants of the same record, in dimensional order.

    Sharing one ``record`` is the whole point: three renderings of one
    measurement cannot contradict each other, whereas three separate checks
    could — and the disagreement would be silent.
    """
    return [render(policy, record, v) for v in VARIANTS]
