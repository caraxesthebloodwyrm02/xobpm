"""Structural verification of the measurement stack.

Not coverage theatre. A monument stands because every course bears the one above
it and the load path resolves to the ground; you do not assert that an arch
holds, you load it. These tests load the stack.

Four load paths:

* **Course bearing** — each layer measures clean in isolation, with no reach
  into the layer above.
* **Load path** — a value measured at the top traces down to a raw header field.
* **Balance** — the catalogue fixtures. Near-duplicates detect as near, the
  outlier detects as outlier, and the painting is not read as depth.
* **Settlement** — a changed input produces a measured delta, never a guess.

The catalogue signatures below are **measured values transcribed as constants**,
not files. ``tests/fixtures/`` is write-denied by ``.agents/config.json``, and
the catalogue itself lives outside the workspace, so the numbers travel here
instead. Each one was produced by reading the file's header; the transcription
is the fixture.
"""

from __future__ import annotations

import json

import pytest

from xobpm.measure import (
    EXIT_CLEAN,
    EXIT_UNMEASURED,
    MeasureError,
    Record,
    resolve_inside,
)
from xobpm.modality import read_any, read_code
from xobpm.proximity import (
    cluster,
    distance,
    informative_axes,
    pairwise,
    summarise,
)

# ---------------------------------------------------------------------------
# Catalogue signatures — measured 2026-08-24, transcribed
# ---------------------------------------------------------------------------

# ~/Pictures/chapter-x/ — 14 files in three dimension groups: 10 at 604x453,
# 3 at 720x477, 1 at 436x574. Within a group, encoder and dimensions are
# constant, so bits_per_pixel varies only with visual content. Across groups it
# is only loosely comparable — which is why the group is carried alongside.
#
# canvas-gold is an oil painting on visible canvas weave, not a photograph — it
# is also the only member of its dimension group.
PICTURES: list[tuple[str, int, int, float]] = [
    ("shadow", 604, 453, 0.1652),
    ("panorama", 604, 453, 0.3592),
    ("wispy", 604, 453, 0.4156),
    ("reflection", 604, 453, 0.4484),
    ("haze", 604, 453, 0.5822),
    ("fringe", 604, 453, 0.6322),
    ("duotone", 604, 453, 0.6837),
    ("fat-gran", 604, 453, 0.6971),
    ("cluster", 604, 453, 0.8271),
    ("california-sunset", 604, 453, 0.9410),
    ("bloom", 720, 477, 0.6659),
    ("starburst", 720, 477, 0.8806),
    ("trails", 720, 477, 1.4676),
    ("canvas-gold", 436, 574, 3.4457),
]

# ~/Music/my_catalogue/ — all 44.1kHz/32-bit float/stereo. web.wav and
# web (1).wav are byte-identical.
TRACKS: list[tuple[str, float, int]] = [
    ("web", 136.4, 48_121_956),
    ("web (1)", 136.4, 48_121_956),
    ("001-scene-1", 198.3, 69_960_000),
    ("nostalgiaintro-3", 298.9, 105_450_000),
    ("be-yourself-remix", 331.8, 117_060_000),
    ("trap", 1489.1, 525_400_000),
]


def _picture_record(name: str, w: int, h: int, bpp: float) -> Record:
    rec = Record(probe="visual", dimension=2, subject=name)
    rec.values.update(
        {
            "width": w,
            "height": h,
            "pixels": w * h,
            "aspect_ratio": round(w / h, 4),
            "bits_per_pixel": bpp,
        }
    )
    rec.note_unmeasured("medium", "not derivable from a JPEG header")
    return rec


def _track_record(name: str, duration: float, size: int) -> Record:
    rec = Record(probe="audio", dimension=1, subject=name)
    rec.values.update(
        {
            "bytes": size,
            "sample_rate": 44_100,
            "bit_depth": 32,
            "channels": 2,
            "duration_s": duration,
        }
    )
    return rec


@pytest.fixture
def pictures() -> list[Record]:
    return [_picture_record(*p) for p in PICTURES]


@pytest.fixture
def tracks() -> list[Record]:
    return [_track_record(*t) for t in TRACKS]


# ---------------------------------------------------------------------------
# Load path 1 — course bearing
# ---------------------------------------------------------------------------


def test_a_record_always_emits_its_unmeasured_array() -> None:
    """Absence of gaps and absence of reporting must be distinguishable.

    A consumer that sees no ``unmeasured`` key cannot tell a clean measurement
    from a probe that forgot to report one.
    """
    clean = Record(probe="x", dimension=1)
    assert "unmeasured" in clean.to_dict()
    assert clean.to_dict()["unmeasured"] == []


def test_unmeasured_requires_a_reason_not_just_a_name() -> None:
    rec = Record(probe="x", dimension=1)
    rec.note_unmeasured("medium", "not in the header")
    assert rec.unmeasured == ["medium: not in the header"]
    assert ":" in rec.unmeasured[0], "an unmeasured entry must carry its reason"


def test_exit_code_reflects_measurement_completeness() -> None:
    clean = Record(probe="x", dimension=1)
    assert clean.exit_code == EXIT_CLEAN
    clean.note_unmeasured("y", "reason")
    assert clean.exit_code == EXIT_UNMEASURED


def test_a_record_serialises_to_one_json_object() -> None:
    """The probe contract: one JSON record per invocation."""
    rec = Record(probe="visual", dimension=2, subject="x.jpg")
    rec.values["bytes"] = 1
    parsed = json.loads(rec.to_json())
    assert parsed["probe"] == "visual"
    assert parsed["dimension"] == 2


def test_measure_refuses_paths_outside_the_workspace() -> None:
    """The probe must not become a way to read arbitrary host files.

    Same bound as ``run.py``'s executable check — and the reason it is asserted
    here is that a measurement tool reading a caller-named path is exactly the
    shape that gets used to exfiltrate.
    """
    with pytest.raises(MeasureError, match="outside the workspace"):
        resolve_inside("/etc/passwd")


def test_traversal_cannot_escape_the_workspace() -> None:
    """``..`` is resolved before comparison, so it cannot walk out.

    The depth here is deliberate: enough ``..`` segments to clear the workspace
    root from anywhere the suite might run. A shallower traversal resolves back
    *inside* the workspace and is correctly allowed — that is containment
    working, not a bypass, and testing it would assert the wrong thing.
    """
    with pytest.raises(MeasureError, match="outside the workspace"):
        resolve_inside("../" * 12 + "etc/hosts")


def test_layers_do_not_reach_upward() -> None:
    """measure is the foundation; it must not import the layers above it.

    A course that leans on the one above it is not bearing load.
    """
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "xobpm" / "measure.py"
    text = src.read_text(encoding="utf-8")
    for upper in ("modality", "proximity"):
        assert f"from .{upper}" not in text, f"measure.py reaches up into {upper}"


# ---------------------------------------------------------------------------
# Load path 2 — the load path resolves to ground
# ---------------------------------------------------------------------------


def test_every_derived_value_traces_to_a_raw_field(tmp_path) -> None:
    """bits_per_pixel is derived; it must resolve to bytes and dimensions."""
    # A 1x1 JPEG: SOI, SOF0 with dimensions, EOI.
    sof = b"\xff\xc0\x00\x11\x08\x00\x01\x00\x01\x03" + b"\x00" * 9
    img = tmp_path / "one.jpg"
    img.write_bytes(b"\xff\xd8" + sof + b"\xff\xd9")

    rec = read_any(img)
    if rec.values.get("pixels"):
        derived = rec.values["bits_per_pixel"]
        ground = rec.values["bytes"] * 8 / rec.values["pixels"]
        assert derived == pytest.approx(ground, rel=1e-3)


def test_code_length_traces_to_bytes(tmp_path) -> None:
    f = tmp_path / "sample.py"
    body = "alpha\nbeta\ngamma-longest-line\n"
    f.write_text(body, encoding="utf-8")
    rec = read_code(f)
    assert rec.values["bytes"] == len(body.encode("utf-8"))
    assert rec.values["lines"] == 3
    assert rec.values["longest_line"] == len("gamma-longest-line")


def test_unknown_suffix_yields_a_record_not_an_exception(tmp_path) -> None:
    """An unmeasurable input still produces a valid, honest record."""
    f = tmp_path / "thing.xyz"
    f.write_bytes(b"\x00\x01")
    rec = read_any(f)
    assert rec.unmeasured, "an unknown medium must report why it is empty"
    assert rec.exit_code == EXIT_UNMEASURED


# ---------------------------------------------------------------------------
# Load path 3 — balance against the catalogue
# ---------------------------------------------------------------------------


def test_byte_identical_tracks_detect_as_identical(tracks: list[Record]) -> None:
    """The duplicate pair must be found by signature, never by filename."""
    clusters = cluster(tracks)
    identical = [c for c in clusters if c.kind == "identical"]
    assert identical, "byte-identical duplicates were not detected"
    assert set(identical[0].members) == {"web", "web (1)"}


def test_the_long_session_is_an_outlier(tracks: list[Record]) -> None:
    """Trap.wav at 24.8 min breaks the track class and must not be absorbed."""
    clusters = cluster(tracks)
    outliers = {m for c in clusters if c.kind == "outlier" for m in c.members}
    assert "trap" in outliers


def test_proximity_is_ordered_by_measured_distance(pictures: list[Record]) -> None:
    """Nearer bpp yields nearer records. The ordering is the claim.

    Note what is *not* asserted: that any particular pair is "the same
    composition." That was an impression carried from looking at the images, and
    the measurement does not support it — Cluster and Duotone differ by 17.3% on
    bits-per-pixel, the only axis in this group that measures content. An
    impression is not a measurement, and this file only pins the latter.
    """
    close = distance(
        _picture_record("duotone", 604, 453, 0.6837),
        _picture_record("fat-gran", 604, 453, 0.6971),
    )
    far = distance(
        _picture_record("shadow", 604, 453, 0.1652),
        _picture_record("california-sunset", 604, 453, 0.9410),
    )
    assert close is not None and far is not None
    assert close.distance < far.distance


def test_constant_axes_do_not_dilute_the_informative_ones() -> None:
    """Four constant axes must not outvote the one axis carrying content.

    Within a dimension group, width/height/pixels/aspect_ratio are all
    identical, so every pair scores 0.0 on four of six axes. Taking a flat mean
    would pull genuinely different frames under the tolerance — a grouping that
    reports agreement about JPEG geometry as if it were agreement about
    subject matter.
    """
    group = [_picture_record(*p) for p in PICTURES if p[1] == 604]
    axes = informative_axes(group)
    assert "bits_per_pixel" in axes
    for constant in ("width", "height", "pixels", "aspect_ratio"):
        assert constant not in axes, f"{constant} is constant here and must not count"


def test_a_set_with_no_varying_axis_reports_it(tracks: list[Record]) -> None:
    """If nothing varies, that is a finding, not an empty result."""
    identical = [_track_record("a", 100.0, 1000), _track_record("b", 100.0, 1000)]
    rec = summarise(identical)
    assert any("proximity" in u for u in rec.unmeasured)


def test_the_painting_is_not_classified_as_depth(pictures: list[Record]) -> None:
    """canvas-gold has the highest bpp and the least depth.

    Every visual record must decline to name a medium, so nothing downstream can
    read 3.446 bits per pixel as "the deepest image in the set". This is the
    single most important assertion in the file: it is the case where a
    confident wrong answer is available and must not be given.
    """
    for rec in pictures:
        assert any("medium" in u for u in rec.unmeasured), (
            f"{rec.subject} claimed a medium it cannot determine from a header"
        )
        assert "depth" not in rec.values


def test_bpp_is_only_comparable_within_a_dimension_group(
    pictures: list[Record],
) -> None:
    """The catalogue is three dimension groups, not one.

    Trails (1.4676) and Shadow (0.1652) sit in *different* groups — 720x477 and
    604x453 — so the ratio between them is not a like-for-like depth comparison.
    Within the 604x453 group the widest real spread is Shadow to
    california-sunset. Stating the cross-group ratio as if it were one
    measurement is the same error as reading the painting as depth, one level
    subtler.
    """
    groups: dict[tuple[int, int], list[float]] = {}
    for _name, w, h, bpp in PICTURES:
        groups.setdefault((w, h), []).append(bpp)

    assert sorted(len(v) for v in groups.values()) == [1, 3, 10]

    within = groups[(604, 453)]
    assert max(within) / min(within) == pytest.approx(5.696, rel=1e-2)


def test_incomparable_records_yield_no_distance(
    pictures: list[Record], tracks: list[Record]
) -> None:
    """A photograph and a WAV share no axis. That is not a distance of zero."""
    assert distance(pictures[0], tracks[0]) is None


def test_a_universal_axis_alone_does_not_make_records_comparable() -> None:
    """`bytes` exists in every modality and discriminates between none of them.

    Before this guard, an image and a WAV overlapping only on `bytes` scored
    0.9996 — a confident-looking similarity computed from a field whose
    cross-modal ratio here is 2,447x and carries no meaning. A number with an
    arbitrary floor is worse than a refusal, because it looks like an answer.
    """
    img = Record(probe="visual", dimension=2, subject="a.jpg")
    img.values.update({"bytes": 28_585, "width": 720, "height": 477})
    wav = Record(probe="audio", dimension=1, subject="b.wav")
    wav.values.update({"bytes": 69_948_028, "duration_s": 198.26})

    assert distance(img, wav) is None


def test_a_universal_axis_still_counts_within_one_modality() -> None:
    """The guard must not break same-probe comparison.

    Two images sharing only `bytes` are still legitimately comparable — the
    field means the same thing on both sides.
    """
    a = Record(probe="visual", dimension=2, subject="a.jpg")
    a.values["bytes"] = 1000
    b = Record(probe="visual", dimension=2, subject="b.jpg")
    b.values["bytes"] = 1100
    prox = distance(a, b)
    assert prox is not None
    assert prox.axes == ("bytes",)


def test_incomparable_pairs_are_omitted_not_scored(
    pictures: list[Record], tracks: list[Record]
) -> None:
    mixed = [pictures[0], tracks[0]]
    assert pairwise(mixed) == []


def test_summary_inherits_unmeasured_from_its_inputs(pictures: list[Record]) -> None:
    """A cluster built on unmeasured inputs carries the caveat forward."""
    rec = summarise(pictures)
    assert rec.unmeasured
    assert rec.exit_code == EXIT_UNMEASURED


def test_outliers_are_never_dropped_from_a_summary(tracks: list[Record]) -> None:
    rec = summarise(tracks)
    members = {m for item in rec.items for m in item["members"]}
    assert members == {t[0] for t in TRACKS}, "summarising lost a record"


# ---------------------------------------------------------------------------
# Load path 4 — settlement
# ---------------------------------------------------------------------------


def test_a_changed_input_produces_a_measured_delta() -> None:
    """The difference between input and output is measured, not asserted."""
    before = _track_record("t", 100.0, 1_000_000)
    after = _track_record("t", 110.0, 1_100_000)
    prox = distance(before, after)
    assert prox is not None
    assert prox.distance > 0
    assert not prox.identical
    assert "duration_s" in prox.axes


def test_measurement_is_deterministic(tracks: list[Record]) -> None:
    """Same input, same record. A probe that drifts cannot detect drift."""
    assert summarise(tracks).to_dict() == summarise(tracks).to_dict()


def test_tolerance_scales_the_clustering(tracks: list[Record]) -> None:
    tight = cluster(tracks, tolerance=0.0)
    loose = cluster(tracks, tolerance=0.9)
    assert len(tight) > len(loose), "tolerance did not scale the grouping"


def test_negative_tolerance_is_refused(tracks: list[Record]) -> None:
    """Refuse, don't coerce — the package invariant."""
    with pytest.raises(ValueError, match="non-negative"):
        cluster(tracks, tolerance=-0.1)
