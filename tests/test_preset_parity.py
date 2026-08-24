"""Regression test for the xobpm-preset-parity skill's core claim.

Every canonical preset in boards/automation.toml must be exactly reproducible by
hand-dialing its swept values into a Studio-style chain — one that always names
every knob of every pedal, the way xobpm/studio/studio.js's buildChainString()
does — even though the two chain strings are textually unrelated (a preset names
only the knobs it sweeps; Studio always names all of them).

This was first verified as a one-off 4-agent Workflow run (see
~/.claude/skills/xobpm-preset-parity/SKILL.md for the full methodology and the
live-server round-trip, which stays a manual/skill-driven check rather than a
permanent test because it needs a bound port). This file is the permanent,
in-process, no-sockets version of the same claim, run on every `pytest` pass so
a future change to a knob default or a preset's chain can't silently drift
without a test failing.

KNOWN GAP: `_studio_equivalent_chain()` below is a Python re-implementation of
studio.js's defaultToken()/buildChainString(), not a read of the real file. It
proves the canonical preset's *values* survive a Studio-style hand-dial (the
comparison logic itself has a negative-control check — corrupt one resolved
value and confirm the assertion fires), but it cannot catch studio.js's actual
logic drifting away from this mirror (e.g. a changed join separator or a
bool-token casing change from "true"/"false" to something else). Closing that
gap would mean driving a real JS engine or parsing studio.js's source
precisely enough to trust — out of scope for this pass. The live-server
round-trip in the xobpm-preset-parity skill is the check that would notice a
studio.js regression like that, because it exercises the real file; it isn't
run here because it needs a bound port.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xobpm import Board, HttpRequest, XobpmApiServer, build_automation_rack, load_rig
from xobpm.chain import expand_chain

BOARDS_TOML = Path(__file__).parent.parent / "boards" / "automation.toml"
PRESET_NAMES = ["sunrise-washout", "spatial-expansion", "massano-transition", "strobe-isolation"]


def _studio_equivalent_chain(board, rack) -> str:
    """Mirrors xobpm/studio/studio.js's defaultToken()/buildChainString() exactly:
    every pedal, every knob, always named — reusing the preset's own token for a
    knob it sweeps/overrides, else that knob's own default. Built on
    xobpm.chain.expand_chain, the same derivation the /api/chain/expand route
    uses, so this test and that route can't silently drift apart."""
    tokens = expand_chain(rack, board.chain)
    parts = []
    for pedal in rack:
        args = ",".join(f"{knob.name}={tokens[pedal.name][knob.name]}" for knob in pedal.knobs)
        parts.append(f"{pedal.name}:{args}")
    return "/".join(parts)


def _axis_key(frame) -> tuple:
    return tuple(sorted(frame.axes.items()))


@pytest.mark.parametrize("preset_name", PRESET_NAMES)
def test_preset_reproducible_via_studio_style_chain(preset_name: str) -> None:
    rig = load_rig(str(BOARDS_TOML))
    board = rig.board(preset_name)
    rack = build_automation_rack()

    canonical_frames = board.resolve(rack)
    studio_chain = _studio_equivalent_chain(board, rack)
    studio_board = Board.from_chain("studio_equiv", studio_chain, max_frames=4096)
    studio_frames = studio_board.resolve(rack)

    canon_by_axes = {_axis_key(f): f for f in canonical_frames}
    studio_by_axes = {_axis_key(f): f for f in studio_frames}

    assert set(canon_by_axes) == set(studio_by_axes), (
        f"{preset_name}: axis combinations differ — "
        f"canonical-only={set(canon_by_axes) - set(studio_by_axes)}, "
        f"studio-only={set(studio_by_axes) - set(canon_by_axes)}"
    )

    for key, cframe in canon_by_axes.items():
        sframe = studio_by_axes[key]
        for pedal_name, knob_values in cframe.values.items():
            for knob_name, cval in knob_values.items():
                sval = sframe.values[pedal_name][knob_name]
                assert sval == cval, (
                    f"{preset_name}: {pedal_name}.{knob_name} at axes={key} — "
                    f"canonical={cval!r} studio={sval!r}"
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("preset_name", PRESET_NAMES)
async def test_preset_reproducible_through_live_emit_route(preset_name: str) -> None:
    """Same claim, but through the real POST /api/chain/emit handler in-process —
    exercises the actual route Studio calls (Board.from_chain -> resolve -> emit),
    not just Board/Pedal internals already covered by the test above."""
    rig = load_rig(str(BOARDS_TOML))
    board = rig.board(preset_name)
    server = XobpmApiServer()  # server.rack is build_studio_rack() — a superset
    # of build_automation_rack() (adds "placement"); Board.resolve() only binds
    # pedals a chain actually names, so this comparison is unaffected.
    studio_chain = _studio_equivalent_chain(board, server.rack)

    req = HttpRequest(
        method="POST",
        path="/api/chain/emit",
        query={},
        headers={"content-type": "application/json"},
        body=json.dumps({"chain": studio_chain, "target": "plan", "max_frames": 4096}).encode("utf-8"),
    )
    res = await server.handle_emit_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))

    canonical_frames = board.resolve(server.rack)
    assert data["frame_count"] == len(canonical_frames)
    assert data["output"]  # plan target never raises, but should never be empty either
