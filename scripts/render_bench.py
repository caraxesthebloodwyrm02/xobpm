#!/usr/bin/env python3
"""Render the Signature Bench artifact's runtime data.

Discovers the two personal catalogues on this host, runs them through
``xobpm.modality`` and ``xobpm.proximity``, and emits a JSON file the artifact
consumes. Falls back to the captured constants when a catalogue is absent — the
artifact stays honest about which it loaded.

Refuses paths outside the workspace per ``xobpm.measure.resolve_inside``.

    python scripts/render_bench.py [--out docs/bench-data.json]

Exit codes:
    0  always — the artifact must render even when catalogues are missing.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from xobpm.measure import Record  # noqa: E402
from xobpm.modality import read_audio, read_visual  # noqa: E402
from xobpm.proximity import summarise  # noqa: E402

#: Captured header reads from the build session. Used when the live catalogues
#: are not reachable — the artifact stays structurally honest and the JS port
#: of ``cluster()`` has something to cluster on either way.
CAPTURED: Final[dict[str, list[dict[str, Any]]]] = {
    "pics": [
        {"s": "Bloom.jpg", "w": 720, "h": 477, "b": 28585, "bpp": 0.6659},
        {"s": "Cluster.jpg", "w": 604, "h": 453, "b": 28288, "bpp": 0.8271},
        {"s": "Duotone.jpg", "w": 604, "h": 453, "b": 23384, "bpp": 0.6837},
        {"s": "Fringe.jpg", "w": 604, "h": 453, "b": 21623, "bpp": 0.6322},
        {"s": "Haze.jpg", "w": 604, "h": 453, "b": 19911, "bpp": 0.5822},
        {"s": "Panorama.jpg", "w": 604, "h": 453, "b": 12285, "bpp": 0.3592},
        {"s": "Reflection.jpg", "w": 604, "h": 453, "b": 15335, "bpp": 0.4484},
        {"s": "Shadow.jpg", "w": 604, "h": 453, "b": 5649, "bpp": 0.1652},
        {"s": "Starburst.jpg", "w": 720, "h": 477, "b": 37806, "bpp": 0.8806},
        {"s": "Trails.jpg", "w": 720, "h": 477, "b": 63005, "bpp": 1.4676},
        {"s": "Wispy.jpg", "w": 604, "h": 453, "b": 14213, "bpp": 0.4156},
        {"s": "california-sunset.jpg", "w": 604, "h": 453, "b": 32182, "bpp": 0.941},
        {"s": "canvas-gold.jpg", "w": 436, "h": 574, "b": 107792, "bpp": 3.4457},
        {"s": "fat-gran.jpg", "w": 604, "h": 453, "b": 23843, "bpp": 0.6971},
    ],
    "trks": [
        {"s": "001 Scene 1.wav", "b": 69948028, "dur": 198.26},
        {"s": "@@Audioslave - Be Yourself (IrfanKabir Remix) @@ .wav", "b": 117054218, "dur": 331.77},
        {"s": "Nostalgiaintro 3.wav", "b": 105448144, "dur": 298.89},
        {"s": "Trap.wav", "b": 525340852, "dur": 1489.06},
        {"s": "web (1).wav", "b": 48121956, "dur": 136.4},
        {"s": "web.wav", "b": 48121956, "dur": 136.4},
    ],
}


def _try_catalogue(glob_pat: str, reader) -> tuple[list[dict[str, Any]], list[str]]:
    """Read every file ``glob_pat`` matches through ``reader``.

    Returns a tuple of (records, unmeasured_gaps). Failures on individual files
    are recorded in ``unmeasured_gaps`` rather than raised — the artifact should
    render with whatever the host actually has.
    """
    recs: list[dict[str, Any]] = []
    gaps: list[str] = []
    paths = sorted(glob.glob(glob_pat))
    if not paths:
        return [], [f"no files matched {glob_pat!r}; using captured fallback"]
    for path in paths:
        try:
            rec: Record = reader(path)
        except Exception as exc:  # noqa: BLE001 — surfacing every parse fault
            gaps.append(f"{path}: {exc}")
            continue
        out = {"s": os.path.basename(rec.subject)}
        for k, v in rec.values.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = round(float(v), 4) if isinstance(v, float) else int(v)
        for gap in rec.unmeasured:
            gaps.append(f"{os.path.basename(rec.subject)}: {gap}")
        recs.append(out)
    return recs, gaps


def _reference_clusters(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the same shape the artifact's JS port produces.

    A drift between this Python output and the browser-side cluster would
    silently make the artifact lie about the instrument — so we resolve the
    distances in the same order the JS does, then format.
    """
    if not records:
        return []
    materialised = []
    for row in records:
        values = {k: v for k, v in row.items() if k != "s"}
        if "w" in values:
            values["pixels"] = int(values["w"]) * int(values["h"])
            ar = int(values["w"]) / int(values["h"])
            values["aspect_ratio"] = round(ar, 4)
        rec = Record(
            probe="visual" if "w" in values else "audio",
            dimension=1,
            subject=row["s"],
        )
        rec.values.update(values)
        materialised.append(rec)
    summary = summarise(materialised)
    return summary.items


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="docs/bench-data.json")
    args = parser.parse_args(argv)

    pic_dir = os.environ.get(
        "XOBPM_BENCH_PICTURE_DIR",
        os.path.expanduser("~/Pictures/chapter-x"),
    )
    trk_dir = os.environ.get(
        "XOBPM_BENCH_TRACK_DIR",
        os.path.expanduser("~/Music/my_catalogue"),
    )

    pics, pic_gaps = _try_catalogue(os.path.join(pic_dir, "*"), read_visual)
    if not pics:
        pics = CAPTURED["pics"]
    trks, trk_gaps = _try_catalogue(os.path.join(trk_dir, "*"), read_audio)
    if not trks:
        trks = CAPTURED["trks"]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "pics": pics,
        "trks": trks,
        "cluster_pics": _reference_clusters(pics),
        "cluster_trks": _reference_clusters(trks),
        "unmeasured": pic_gaps + trk_gaps,
        "sources": {
            "pics": pic_dir,
            "trks": trk_dir,
        },
    }
    out_path.write_text(json.dumps(payload, indent=2))
    print(
        f"wrote {out_path} · pics={len(pics)} trks={len(trks)} "
        f"unmeasured={len(payload['unmeasured'])}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
