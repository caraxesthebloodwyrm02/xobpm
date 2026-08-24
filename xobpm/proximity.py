"""The Y lens: proximity between measured records.

Length says how big a thing is. Depth says how far it reaches. Range says
**which things sit near which** — and that is the lens the catalogue was chosen
to exercise, because both catalogues share one shape: near-duplicates plus one
outlier that breaks the class.

Two records are near when their measured signatures are close. Nothing here
reads a filename. Filenames in the catalogue are generated and carry no meaning,
so a proximity claim resting on one would be a claim about the file browser, not
about the material.

**Identical and near are different findings.** Two byte-identical files are a
storage fact. Two files that are 4% apart on every axis are the same composition
photographed twice — a different thing entirely, and the one a naive sampler
double-counts. :func:`cluster` separates them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from .measure import Record

#: Default relative distance below which two records are called near. Chosen so
#: the same composition shot twice clusters, while two different frames from one
#: session do not. Callers override it; it is not a universal constant.
DEFAULT_TOLERANCE: Final[float] = 0.08


@dataclass(frozen=True, slots=True)
class Proximity:
    """How near two records sit, and on which axes that was decided."""

    a: str
    b: str
    distance: float
    axes: tuple[str, ...]
    identical: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "a": self.a,
            "b": self.b,
            "distance": round(self.distance, 4),
            "axes": list(self.axes),
            "identical": self.identical,
        }


@dataclass(slots=True)
class Cluster:
    """A set of records that are mutually near."""

    members: list[str] = field(default_factory=list)
    kind: str = "near"

    def to_dict(self) -> dict[str, object]:
        return {"members": sorted(self.members), "kind": self.kind, "size": len(self.members)}


def _shared_numeric_axes(
    a: Record, b: Record, only: tuple[str, ...] | None = None
) -> tuple[str, ...]:
    """Axes both records measured numerically.

    Only shared axes can carry a distance. Comparing an image's
    ``bits_per_pixel`` against a WAV's ``duration_s`` is not a small distance;
    it is not a distance at all.

    ``only`` narrows the result to a caller-supplied allow-list, used by
    :func:`pairwise` to drop axes that are constant across a set.
    """
    keys = a.values.keys() & b.values.keys()
    if only is not None:
        keys &= set(only)
    return tuple(
        sorted(
            k
            for k in keys
            if isinstance(a.values[k], (int, float))
            and isinstance(b.values[k], (int, float))
            and not isinstance(a.values[k], bool)
            and not isinstance(b.values[k], bool)
        )
    )


#: Axes that exist in every modality and therefore discriminate between none of
#: them. A JPEG, a WAV and a Python file all have a byte count; that a WAV is
#: 2,447x larger than an image says nothing about whether they resemble each
#: other. Comparing across modalities on these alone produces a confident number
#: with no meaning behind it, which is worse than refusing.
UNIVERSAL_AXES: Final[frozenset[str]] = frozenset({"bytes"})


def distance(
    a: Record, b: Record, *, only: tuple[str, ...] | None = None
) -> Proximity | None:
    """Relative distance between two records, or ``None`` if incomparable.

    Distance is the mean relative difference across every shared numeric axis.
    Relative rather than absolute, because the axes have incompatible units — a
    4-pixel difference and a 4-second difference are not the same size of
    disagreement.

    Returns ``None`` when the records share no numeric axis. That is not a
    distance of zero; it is the absence of a measurement, and collapsing the two
    is exactly the error this module exists to avoid.
    """
    axes = _shared_numeric_axes(a, b, only)
    if not axes:
        return None

    # Refuse a comparison resting only on axes every modality shares. Two
    # records from different probes overlapping on `bytes` alone are not nearly
    # identical — they are incomparable, and the arithmetic cannot tell the
    # difference. Returning None here is the same answer as no shared axis at
    # all, because it is the same situation: no evidence of similarity.
    if a.probe != b.probe and not (set(axes) - UNIVERSAL_AXES):
        return None

    total = 0.0
    for axis in axes:
        va = float(a.values[axis])
        vb = float(b.values[axis])
        scale = max(abs(va), abs(vb))
        # Two zeros agree perfectly; there is no relative difference to take.
        total += 0.0 if scale == 0.0 else abs(va - vb) / scale

    mean = total / len(axes)
    return Proximity(
        a=a.subject,
        b=b.subject,
        distance=mean,
        axes=axes,
        identical=mean == 0.0,
    )


def informative_axes(records: list[Record]) -> tuple[str, ...]:
    """Axes that actually vary across the set.

    An axis every record agrees on carries no discriminating information, and
    including it in a mean *dilutes* the axes that do. The catalogue is the
    worked example: within one dimension group ``width``, ``height``, ``pixels``
    and ``aspect_ratio`` are all constant, so four zero-distance axes outvote
    ``bits_per_pixel`` — the only axis measuring content — and pull genuinely
    different frames under the tolerance.

    Constants are not wrong, they are just not *evidence*. Dropping them is what
    keeps proximity a statement about content rather than about file format.
    """
    numeric: dict[str, set[float]] = {}
    for rec in records:
        for k, v in rec.values.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                numeric.setdefault(k, set()).add(float(v))
    return tuple(sorted(k for k, vals in numeric.items() if len(vals) > 1))


def pairwise(records: list[Record], *, restrict: bool = True) -> list[Proximity]:
    """Every comparable pair, nearest first.

    With ``restrict`` (the default), distances are taken only over axes that
    vary across ``records`` — see :func:`informative_axes`. Pass
    ``restrict=False`` to compare over every shared axis, which is the right
    choice when the records are not a set being compared against each other.

    Incomparable pairs are omitted rather than scored — see :func:`distance`.
    """
    axes = informative_axes(records) if restrict else None
    out: list[Proximity] = []
    for i, a in enumerate(records):
        for b in records[i + 1 :]:
            prox = distance(a, b, only=axes)
            if prox is not None:
                out.append(prox)
    return sorted(out, key=lambda p: (p.distance, p.a, p.b))


def cluster(
    records: list[Record], *, tolerance: float = DEFAULT_TOLERANCE
) -> list[Cluster]:
    """Group records that sit within ``tolerance`` of each other.

    Single-member clusters are returned too. An element near nothing is the
    outlier, and the outlier is the finding — dropping it would hide precisely
    the case the catalogue was chosen to test.
    """
    if tolerance < 0:
        raise ValueError(f"tolerance must be non-negative, got {tolerance}")

    names = [r.subject for r in records]
    parent = {n: n for n in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    identical: set[str] = set()
    for prox in pairwise(records):
        if prox.distance <= tolerance:
            ra, rb = find(prox.a), find(prox.b)
            if ra != rb:
                parent[ra] = rb
            if prox.identical:
                identical.update((prox.a, prox.b))

    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)

    out: list[Cluster] = []
    for members in groups.values():
        if len(members) == 1:
            kind = "outlier"
        elif all(m in identical for m in members):
            kind = "identical"
        else:
            kind = "near"
        out.append(Cluster(members=members, kind=kind))
    return sorted(out, key=lambda c: (-len(c.members), sorted(c.members)[0]))


def summarise(records: list[Record], *, tolerance: float = DEFAULT_TOLERANCE) -> Record:
    """Roll a set of records up into one range-dimension record."""
    rec = Record(probe="range", dimension=2, subject=f"{len(records)} records")
    clusters = cluster(records, tolerance=tolerance)
    rec.values["tolerance"] = tolerance
    rec.values["records"] = len(records)
    rec.values["clusters"] = len(clusters)
    rec.values["outliers"] = sum(1 for c in clusters if c.kind == "outlier")
    rec.items = [c.to_dict() for c in clusters]

    # Which axes carried the decision. A grouping is only interpretable if the
    # reader can see what it was decided on — without this, a cluster formed on
    # file size alone is indistinguishable from one formed on content.
    axes = informative_axes(records)
    rec.values["axes"] = list(axes)
    if not axes:
        rec.note_unmeasured(
            "proximity",
            "no axis varies across these records; every pair is identical on "
            "every shared measurement",
        )

    # Inherited gaps stay visible. A cluster built from records that could not
    # measure their own medium is a cluster with a caveat, and flattening that
    # away would let an unmeasured input produce a confident grouping.
    for r in records:
        for gap in r.unmeasured:
            rec.note_unmeasured(r.subject, gap)
    return rec
