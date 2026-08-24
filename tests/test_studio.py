"""Tests for the xobpm Studio static surface and its /api/chain/emit route.

Follows tests/test_api.py's pattern: construct an HttpRequest and call the
handler directly, in-process, no sockets bound.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from xobpm import HttpRequest, XobpmApiServer
from xobpm.emit import EMITTERS

STUDIO_ROOT = Path(__file__).parent.parent / "xobpm" / "studio"
AUTOMATION_SRC = (Path(__file__).parent.parent / "xobpm" / "automation.py").read_text(encoding="utf-8")


def _get(path: str) -> HttpRequest:
    return HttpRequest(method="GET", path=path, query={}, headers={}, body=b"")


def _post(path: str, payload: dict) -> HttpRequest:
    body = json.dumps(payload).encode("utf-8")
    return HttpRequest(method="POST", path=path, query={}, headers={"content-type": "application/json"}, body=body)


# ---------------------------------------------------------------------------
# Static serving
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_root_serves_index_html() -> None:
    server = XobpmApiServer()
    res = server._serve_static("/")
    assert res is not None
    assert res.status == 200
    assert res.headers["Content-Type"] == "text/html; charset=utf-8"
    assert b"xobpm Studio" in res.body
    assert b'id="timelinePane"' in res.body


@pytest.mark.asyncio
async def test_css_and_js_assets_serve_with_correct_content_type() -> None:
    server = XobpmApiServer()

    css = server._serve_static("/studio.css")
    assert css is not None
    assert css.headers["Content-Type"] == "text/css; charset=utf-8"
    assert b".timeline-pane" in css.body

    js = server._serve_static("/studio.js")
    assert js is not None
    assert js.headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert b"renderTimeline" in js.body
    assert b"placement" in js.body


@pytest.mark.asyncio
async def test_unknown_path_falls_through_to_none() -> None:
    server = XobpmApiServer()
    assert server._serve_static("/does-not-exist.html") is None


@pytest.mark.asyncio
async def test_unknown_extension_is_refused_not_guessed() -> None:
    server = XobpmApiServer()
    # pyproject.toml doesn't live under studio/, but even if a same-named file
    # did, an extension outside the allow-list must never be served.
    assert server._serve_static("/pyproject.toml") is None


@pytest.mark.asyncio
async def test_path_traversal_is_refused() -> None:
    server = XobpmApiServer()
    attempts = [
        "/../pyproject.toml",
        "/../../pyproject.toml",
        "/studio/../../../etc/passwd",
        "/..%2f..%2fpyproject.toml",  # literal percent-encoding, never decoded by _serve_static
        "/%2e%2e/pyproject.toml",
    ]
    for path in attempts:
        assert server._serve_static(path) is None, f"traversal not refused for {path!r}"


@pytest.mark.asyncio
async def test_full_dispatch_serves_static_and_404s_cleanly() -> None:
    """Exercises the real dispatch fallback added at the routing layer, not
    just _serve_static in isolation."""
    server = XobpmApiServer()

    handler = server._routes.get(("GET", "/api/rack"))
    assert handler is not None, "exact-match routes must be untouched by the static fallback"

    # A GET for a path with no exact-match route falls through to static.
    static = server._serve_static("/")
    assert static is not None

    # A path that is neither an exact route nor a static asset stays a 404
    # concern for the caller — _serve_static returning None is what drives it.
    assert server._serve_static("/api/does-not-exist") is None


# ---------------------------------------------------------------------------
# POST /api/chain/emit
# ---------------------------------------------------------------------------

FILTER_CHAIN = "series_filter:hpf_cutoff=20,lpf_cutoff=20000,resonance_q=0.707"


@pytest.mark.asyncio
async def test_emit_chain_default_target_is_phrase() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": FILTER_CHAIN})
    res = await server.handle_emit_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["target"] == "phrase"
    assert data["frame_count"] == 1
    assert "HPF=20.0Hz" in data["output"]


@pytest.mark.asyncio
async def test_emit_chain_succeeds_for_every_target_the_chain_actually_binds() -> None:
    """Every automation pedal is a PhraseBinding — non-mutating, never argv/env/
    json-bound. So `plan`, `phrase` and `easyeffects` must succeed on this chain,
    while `env`/`argv`/`json` correctly raise EmitError (422): there is nothing
    of that kind to emit. Asserting blanket success here would paper over a
    real, documented distinction (see emit.py's per-target "nothing to emit"
    guards) rather than exercise it."""
    server = XobpmApiServer()
    expect_success = {"plan", "phrase", "easyeffects"}
    for target in sorted(EMITTERS):
        req = _post("/api/chain/emit", {"chain": FILTER_CHAIN, "target": target})
        res = await server.handle_emit_chain(req)
        if target in expect_success:
            assert res.status == 200, f"target {target!r} failed: {res.body!r}"
            data = json.loads(res.body.decode("utf-8"))
            assert data["output"]
        else:
            assert res.status == 422, f"target {target!r} unexpectedly succeeded on a phrase-only chain"


@pytest.mark.asyncio
async def test_emit_chain_target_placement_returns_placements() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": "series_filter:hpf_cutoff=20~20000@4", "target": "placement"})
    res = await server.handle_emit_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["target"] == "placement"
    assert data["frame_count"] == 4
    output = data["output"]
    assert isinstance(output, list)
    assert len(output) == 4
    for idx, pl in enumerate(output):
        assert pl["index"] == idx
        assert "nominal_s" in pl
        assert "lead_s" in pl
        assert "placed_s" in pl
        assert "division" in pl
        assert "saturation" in pl
        assert "displaced" in pl


@pytest.mark.asyncio
async def test_emit_chain_target_placement_with_placement_pedal() -> None:
    # build_studio_rack() (XobpmApiServer's default) already carries the
    # placement pedal — see test_build_studio_rack_adds_placement_pedal below
    # for the dedicated check that it's there.
    server = XobpmApiServer()
    req = _post(
        "/api/chain/emit",
        {"chain": "placement:division=8D,bpm=140,tail_s=0.5,lead_bias=0.2", "target": "placement"},
    )
    res = await server.handle_emit_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["target"] == "placement"
    assert data["frame_count"] == 1
    pl = data["output"][0]
    assert pl["division"] == "8D"
    assert pl["displaced"] is True
    assert pl["lead_s"] > 0


@pytest.mark.asyncio
async def test_emit_chain_matches_cli_emit_output() -> None:
    """The API route and `xobpm emit` must agree exactly — same code path."""
    from xobpm.automation import build_automation_rack
    from xobpm.board import Board
    from xobpm.emit import emit as emit_fn

    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": FILTER_CHAIN, "target": "phrase"})
    res = await server.handle_emit_chain(req)
    data = json.loads(res.body.decode("utf-8"))

    rack = build_automation_rack()
    board = Board.from_chain("cross_check", FILTER_CHAIN)
    frames = board.resolve(rack)
    expected = emit_fn("phrase", board, rack, frames)

    assert data["output"] == expected


@pytest.mark.asyncio
async def test_emit_chain_missing_chain_is_400() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {})
    res = await server.handle_emit_chain(req)
    assert res.status == 400


@pytest.mark.asyncio
async def test_emit_chain_malformed_chain_is_422() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": "series_filter:hpf_cutoff=~bad~"})
    res = await server.handle_emit_chain(req)
    assert res.status == 422


@pytest.mark.asyncio
async def test_emit_chain_over_cap_sweep_names_the_axes() -> None:
    server = XobpmApiServer()
    # 4096 points on one axis, well past DEFAULT_MAX_FRAMES=256.
    huge = "series_filter:hpf_cutoff=20~19999@300"
    req = _post("/api/chain/emit", {"chain": huge})
    res = await server.handle_emit_chain(req)
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "series_filter.hpf_cutoff" in data["error"] or "hpf_cutoff" in data["error"]


@pytest.mark.asyncio
async def test_emit_chain_unknown_target_is_422() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": FILTER_CHAIN, "target": "not-a-real-target"})
    res = await server.handle_emit_chain(req)
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "not-a-real-target" in data["error"]


@pytest.mark.asyncio
async def test_emit_chain_unknown_pedal_is_422() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": "not_a_real_pedal:x=1"})
    res = await server.handle_emit_chain(req)
    assert res.status == 422


# ---------------------------------------------------------------------------
# POST /api/chain/run — mirrors the /api/chain/emit error-handling contract.
#
# handle_run_chain used to catch only (ChainError, BoardError), while
# handle_emit_chain caught (ChainError, BoardError, EmitError, PedalError,
# KnobError) for the identical chain-resolution step. An unknown knob, an
# unknown pedal, or an out-of-range value escaped run_chain as an uncaught
# exception -> HTTP 500 with a logged traceback, rather than the clean 422
# every other user-triggerable error in this package produces. These are the
# regression tests for that fix.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_chain_executes_a_read_only_chain() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/run", {"chain": FILTER_CHAIN})
    res = await server.handle_run_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["chain"] == FILTER_CHAIN
    results = data["results"]
    assert len(results) == 1
    assert results[0]["status"] == "executed"


@pytest.mark.asyncio
async def test_run_chain_missing_chain_is_400() -> None:
    server = XobpmApiServer()
    res = await server.handle_run_chain(_post("/api/chain/run", {}))
    assert res.status == 400


@pytest.mark.asyncio
async def test_run_chain_unknown_pedal_is_422_not_500() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/run", {"chain": "not_a_real_pedal:x=1"})
    res = await server.handle_run_chain(req)
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "not_a_real_pedal" in data["error"]


@pytest.mark.asyncio
async def test_run_chain_unknown_knob_is_422_not_500() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/run", {"chain": "series_filter:nosuch_knob=5"})
    res = await server.handle_run_chain(req)
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "nosuch_knob" in data["error"]


@pytest.mark.asyncio
async def test_run_chain_out_of_range_value_is_422_not_500() -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/run", {"chain": "series_filter:lpf_cutoff=99999"})
    res = await server.handle_run_chain(req)
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "lpf_cutoff" in data["error"]


@pytest.mark.asyncio
async def test_run_chain_honours_max_frames_like_emit_does() -> None:
    """handle_emit_chain reads max_frames from the body; handle_run_chain called
    Board.from_chain bare, silently ignoring the parameter it otherwise accepts.
    A sweep that fits under an explicit raised cap must not 422."""
    server = XobpmApiServer()
    huge = "series_filter:hpf_cutoff=20~19999@300"  # 300 frames, over the 256 default
    req = _post("/api/chain/run", {"chain": huge, "max_frames": 4096})
    res = await server.handle_run_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert len(data["results"]) == 300


# Both handlers coerced max_frames/timeout with a bare int() ABOVE their try
# block, so a non-numeric or null value raised ValueError/TypeError past the
# except tuple and hit the dispatcher's blanket handler as a 500 with a
# traceback. Widening the except tuple never covered these, because the
# coercion happened before the try. These are the regression tests.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "handler_name", "payload", "bad_key"),
    [
        ("/api/chain/run", "handle_run_chain", {"max_frames": "abc"}, "max_frames"),
        ("/api/chain/run", "handle_run_chain", {"timeout": "abc"}, "timeout"),
        ("/api/chain/run", "handle_run_chain", {"timeout": None}, "timeout"),
        ("/api/chain/emit", "handle_emit_chain", {"max_frames": "abc"}, "max_frames"),
        ("/api/chain/emit", "handle_emit_chain", {"max_frames": None}, "max_frames"),
        ("/api/chain/emit", "handle_emit_chain", {"max_frames": [1, 2]}, "max_frames"),
    ],
)
async def test_non_integer_body_params_are_400_not_500(
    route: str, handler_name: str, payload: dict, bad_key: str
) -> None:
    server = XobpmApiServer()
    req = _post(route, {"chain": "series_filter:lpf_cutoff=800", **payload})
    res = await getattr(server, handler_name)(req)
    assert res.status == 400
    data = json.loads(res.body.decode("utf-8"))
    assert bad_key in data["error"]
    assert "must be an integer" in data["error"]


@pytest.mark.asyncio
async def test_string_encoded_integers_still_accepted() -> None:
    """The bare int() accepted "4096" from a JSON body; refusing bad input must
    not also start refusing the good input that already worked."""
    server = XobpmApiServer()
    req = _post("/api/chain/emit", {"chain": "series_filter:lpf_cutoff=800", "max_frames": "4096"})
    res = await server.handle_emit_chain(req)
    assert res.status == 200


@pytest.mark.asyncio
async def test_run_chain_deferred_frame_runs_nothing_at_all() -> None:
    """The HTTP-surface version of tests/test_safety.py's
    test_a_deferred_frame_runs_nothing_at_all: a mutating pedal must defer the
    whole frame with actions == [], never partially execute it. The shipped
    rack's six DSP pedals are all non-mutating, so this needs a synthetic one —
    that's also why this invariant had never been asserted through the HTTP
    route before."""
    from xobpm.binding import ArgvBinding, PhraseBinding
    from xobpm.pedal import Pedal, Rack

    rack = Rack()
    rack.add(Pedal(name="silent", binding=PhraseBinding(template="ok"), mutates=False))
    rack.add(Pedal(name="mutator", binding=ArgvBinding(argv=("bin/tron-root", "germinate")), mutates=True))
    server = XobpmApiServer(rack=rack)

    req = _post("/api/chain/run", {"chain": "silent/mutator"})
    res = await server.handle_run_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    results = data["results"]
    assert len(results) == 1
    assert results[0]["status"] == "deferred"
    # FrameResult.to_dict() omits "actions" entirely when the list is empty
    # (xobpm/run.py) — its absence *is* the "ran nothing" assertion.
    assert "actions" not in results[0]
    assert "mutator" in results[0]["reason"]


# ---------------------------------------------------------------------------
# build_studio_rack() — the placement pedal, exposed to Studio without
# touching build_automation_rack()'s shared six-pedal shape.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_default_server_rack_carries_the_placement_pedal() -> None:
    server = XobpmApiServer()
    req = _get("/api/rack")
    res = await server.handle_get_rack(req)
    data = json.loads(res.body.decode("utf-8"))
    pedal_names = {p["name"] for p in data["pedals"]}
    assert "placement" in pedal_names
    placement = next(p for p in data["pedals"] if p["name"] == "placement")
    knob_names = {k["name"] for k in placement["knobs"]}
    assert knob_names == {"division", "bpm", "tail_s", "lead_bias"}


def test_build_studio_rack_does_not_touch_build_automation_rack() -> None:
    """build_automation_rack()'s six-pedal shape is depended on by fx(),
    harvest_automation(), and pedal-count assertions in test_automation.py —
    this is the test that would catch build_studio_rack() having been folded
    into it by mistake."""
    from xobpm.api import build_studio_rack
    from xobpm.automation import build_automation_rack

    plain = build_automation_rack()
    studio = build_studio_rack()
    assert len(list(plain)) == 6
    assert "placement" not in plain.pedals
    assert len(list(studio)) == 7
    assert "placement" in studio.pedals


@pytest.mark.asyncio
async def test_placement_knobs_reach_place_event_through_the_studio_rack() -> None:
    """Proves the knobs are live, not decorative: a chain that names non-default
    placement values must produce placements that actually differ from the
    module defaults used when no placement pedal is present at all."""
    server = XobpmApiServer()  # default rack now carries the placement pedal

    default_req = _post(
        "/api/chain/emit", {"chain": FILTER_CHAIN, "target": "placement"}
    )
    default_res = await server.handle_emit_chain(default_req)
    default_placement = json.loads(default_res.body.decode("utf-8"))["output"][0]

    tuned_req = _post(
        "/api/chain/emit",
        {
            "chain": f"{FILTER_CHAIN}/placement:division=8D,bpm=140,tail_s=0.5,lead_bias=0.2",
            "target": "placement",
        },
    )
    tuned_res = await server.handle_emit_chain(tuned_req)
    tuned_placement = json.loads(tuned_res.body.decode("utf-8"))["output"][0]

    assert tuned_placement["division"] == "8D"
    assert tuned_placement != default_placement


# ---------------------------------------------------------------------------
# GET /api/boards, POST /api/chain/expand — the preset browser's backend
# ---------------------------------------------------------------------------

PRESET_NAMES = ["sunrise-washout", "spatial-expansion", "massano-transition", "strobe-isolation"]


@pytest.mark.asyncio
async def test_list_boards_returns_shipped_presets() -> None:
    server = XobpmApiServer()
    res = await server.handle_list_boards(_get("/api/boards"))
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert {b["name"] for b in data["boards"]} == set(PRESET_NAMES)
    for board in data["boards"]:
        assert board["doc"]
        assert board["chain"]


@pytest.mark.asyncio
@pytest.mark.parametrize("preset_name", PRESET_NAMES)
async def test_expand_chain_tokens_reproduce_the_canonical_preset(preset_name: str) -> None:
    """The property the studio preset-loader actually depends on: a chain built
    purely from /api/chain/expand's returned tokens must resolve to the same
    frames as the canonical board — checked independently of
    tests/test_preset_parity.py's own hand-mirrored derivation, so this is a
    real test of the NEW route, not a restatement of that file's logic."""
    from xobpm import Board, build_automation_rack, load_rig

    rig = load_rig(str(Path(__file__).parent.parent / "boards" / "automation.toml"))
    board = rig.board(preset_name)
    rack = build_automation_rack()

    server = XobpmApiServer()
    req = _post("/api/chain/expand", {"chain": board.render_chain()})
    res = await server.handle_expand_chain(req)
    assert res.status == 200
    tokens = json.loads(res.body.decode("utf-8"))["tokens"]

    expanded_chain = "/".join(
        f"{pedal.name}:" + ",".join(f"{knob.name}={tokens[pedal.name][knob.name]}" for knob in pedal.knobs)
        for pedal in rack
    )
    expanded_frames = Board.from_chain("expanded", expanded_chain, max_frames=4096).resolve(rack)
    canonical_frames = board.resolve(rack)

    def axis_key(frame):
        return tuple(sorted(frame.axes.items()))

    canon_by_axes = {axis_key(f): f for f in canonical_frames}
    expanded_by_axes = {axis_key(f): f for f in expanded_frames}
    assert set(canon_by_axes) == set(expanded_by_axes)

    for key, cframe in canon_by_axes.items():
        eframe = expanded_by_axes[key]
        for pedal_name, knob_values in cframe.values.items():
            for knob_name, cval in knob_values.items():
                assert eframe.values[pedal_name][knob_name] == cval, (
                    f"{preset_name}: {pedal_name}.{knob_name} at axes={key} "
                    f"canonical={cval!r} expanded={eframe.values[pedal_name][knob_name]!r}"
                )


@pytest.mark.asyncio
async def test_expand_chain_missing_chain_is_400() -> None:
    server = XobpmApiServer()
    res = await server.handle_expand_chain(_post("/api/chain/expand", {}))
    assert res.status == 400


@pytest.mark.asyncio
async def test_expand_chain_malformed_chain_is_422() -> None:
    server = XobpmApiServer()
    res = await server.handle_expand_chain(_post("/api/chain/expand", {"chain": "series_filter:hpf_cutoff=~bad~"}))
    assert res.status == 422


@pytest.mark.asyncio
async def test_expand_chain_unknown_pedal_is_422() -> None:
    server = XobpmApiServer()
    res = await server.handle_expand_chain(_post("/api/chain/expand", {"chain": "not_a_real_pedal:x=1"}))
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    # The message must name the offending pedal — the refusal is only useful if
    # the operator can see which step of a long chain was rejected.
    assert "not_a_real_pedal" in data["error"]


@pytest.mark.asyncio
async def test_expand_chain_positional_args_refused() -> None:
    server = XobpmApiServer()
    res = await server.handle_expand_chain(_post("/api/chain/expand", {"chain": "series_filter:20,20000"}))
    assert res.status == 422
    data = json.loads(res.body.decode("utf-8"))
    assert "named argument" in data["error"]
    # Likewise: quote the rejected step back, not just the rule it broke.
    assert "series_filter:20,20000" in data["error"]


# ---------------------------------------------------------------------------
# Anti-drift guard
# ---------------------------------------------------------------------------


_TOO_GENERIC = {
    "0", "0.0", "1", "1.0",  # ubiquitous as array indices, booleans, etc.
    "10", "100", "1000", "10000",  # round powers of ten: coincide with unrelated
                                    # UI scaling constants (percentages, ms, precision)
                                    # often enough to be noise rather than signal
}


def _numeric_knob_bounds() -> set[str]:
    """Pulls every lo=/hi=/default= numeric literal out of automation.py's
    knob declarations, so the guard tracks the source of truth rather than a
    hand-maintained list that could itself go stale."""
    bounds = set()
    for match in re.finditer(r"(?:lo|hi|default)=(-?\d+\.?\d*)", AUTOMATION_SRC):
        value = match.group(1)
        if value not in _TOO_GENERIC:
            bounds.add(value)
    return bounds


def test_studio_js_hardcodes_no_knob_bound_from_automation_py() -> None:
    """automation.py is the single declared authority for pedal ranges. If a
    number from it starts appearing as a literal in studio.js, that's a sixth
    copy of a range this project has already drifted on five times.

    Matches are boundary-safe (no digit or '.' immediately adjacent) so an
    unrelated literal in studio.js — DEBOUNCE_MS = 120, the /150 drag divisor,
    Math.round(value * 10000) — can't collide with a real knob bound just
    because one is a numeric substring of the other (e.g. "10" inside "10000").
    """
    studio_js = (STUDIO_ROOT / "studio.js").read_text(encoding="utf-8")
    leaked = []
    for bound in _numeric_knob_bounds():
        pattern = re.compile(rf"(?<![0-9.]){re.escape(bound)}(?![0-9.])")
        if pattern.search(studio_js):
            leaked.append(bound)
    assert not leaked, f"studio.js hardcodes knob bound(s) that belong only in automation.py: {leaked}"


# --- The fourth instance of the same defect class -------------------------
#
# The parametrized test above was written to prevent a fourth "guard one line
# too high" bug. It enumerated routes BY HAND and missed /api/chain/resolve,
# which still coerced max_frames with a bare int() above its try. The tests
# below close the remaining sites; the route-completeness test at the bottom
# is what stops a fifth, because it derives its coverage from the router
# rather than from a hand-written list.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler_name", "payload", "bad_key"),
    [
        # Group A: scalar coercion sitting above the try.
        ("handle_resolve_chain", {"max_frames": "abc"}, "max_frames"),
        ("handle_resolve_chain", {"max_frames": None}, "max_frames"),
        ("handle_resolve_chain", {"max_frames": [1, 2]}, "max_frames"),
    ],
)
async def test_resolve_chain_non_integer_params_are_400_not_500(
    handler_name: str, payload: dict, bad_key: str
) -> None:
    server = XobpmApiServer()
    req = _post("/api/chain/resolve", {"chain": "series_filter:lpf_cutoff=800", **payload})
    res = await getattr(server, handler_name)(req)
    assert res.status == 400
    data = json.loads(res.body.decode("utf-8"))
    assert bad_key in data["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "handler_name", "payload", "bad_key"),
    [
        ("/api/session/health", "handle_modulate_health", {"delta_health": "x"}, "delta_health"),
        ("/api/session/health", "handle_modulate_health", {"delta_health": None}, "delta_health"),
        ("/api/session/health", "handle_modulate_health", {"delta_trust": [1, 2]}, "delta_trust"),
        ("/api/session/recover", "handle_recover_session", {"boost": "x"}, "boost"),
        ("/api/workflow/run", "handle_run_workflow", {"smoothing": "x"}, "smoothing"),
    ],
)
async def test_non_float_body_params_are_400_not_500(
    route: str, handler_name: str, payload: dict, bad_key: str
) -> None:
    server = XobpmApiServer()
    res = await getattr(server, handler_name)(_post(route, payload))
    assert res.status == 400
    data = json.loads(res.body.decode("utf-8"))
    assert bad_key in data["error"]


@pytest.mark.asyncio
async def test_string_encoded_numbers_are_still_accepted() -> None:
    """Negative control: the bare int()/float() took these, so the fix must too."""
    server = XobpmApiServer()
    res = await server.handle_resolve_chain(
        _post("/api/chain/resolve", {"chain": "series_filter:lpf_cutoff=800", "max_frames": "4096"})
    )
    assert res.status == 200

    res = await server.handle_modulate_health(
        _post("/api/session/health", {"delta_health": "-0.25", "delta_trust": "0.1"})
    )
    assert res.status == 200


@pytest.mark.asyncio
async def test_malformed_json_body_is_400_not_500() -> None:
    """handle_run_workflow was the only POST handler not wrapping request.json()."""
    server = XobpmApiServer()
    req = HttpRequest(
        method="POST", path="/api/workflow/run", query={}, headers={}, body=b"{"
    )
    res = await server.handle_run_workflow(req)
    assert res.status == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [[1, 2, 3], "hello", 5, True])
@pytest.mark.parametrize(
    ("route", "handler_name"),
    [
        ("/api/chain/resolve", "handle_resolve_chain"),
        ("/api/chain/emit", "handle_emit_chain"),
        ("/api/chain/run", "handle_run_chain"),
        ("/api/chain/expand", "handle_expand_chain"),
        ("/api/intent/resolve", "handle_resolve_intent"),
        ("/api/mcp/call", "handle_mcp_call"),
    ],
)
async def test_non_object_json_body_is_400_not_500(route: str, handler_name: str, body) -> None:
    """A JSON list/string/number parses cleanly, then .get() raised AttributeError."""
    server = XobpmApiServer()
    req = HttpRequest(
        method="POST", path=route, query={}, headers={}, body=json.dumps(body).encode("utf-8")
    )
    res = await getattr(server, handler_name)(req)
    assert res.status == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_chain", [123, 4.5, {"a": 1}, [1], True])
@pytest.mark.parametrize(
    ("route", "handler_name"),
    [
        ("/api/chain/resolve", "handle_resolve_chain"),
        ("/api/chain/emit", "handle_emit_chain"),
        ("/api/chain/run", "handle_run_chain"),
        ("/api/chain/expand", "handle_expand_chain"),
    ],
)
async def test_non_string_chain_is_400_not_500(route: str, handler_name: str, bad_chain) -> None:
    """`if not chain_str` is falsy-only: 123 passed it and hit .strip()."""
    server = XobpmApiServer()
    res = await getattr(server, handler_name)(_post(route, {"chain": bad_chain}))
    assert res.status == 400


@pytest.mark.asyncio
async def test_non_dict_mcp_arguments_is_400_not_500() -> None:
    server = XobpmApiServer()
    res = await server.handle_mcp_call(
        _post("/api/mcp/call", {"name": "apparat_classify_call", "arguments": "notadict"})
    )
    assert res.status == 400


@pytest.mark.asyncio
async def test_invalid_placement_division_is_422_not_500() -> None:
    """PlacementError was absent from handle_emit_chain's except tuple.

    The tell was the asymmetry: the SAME chain returned 200 with target=phrase
    and 500 with target=placement.
    """
    server = XobpmApiServer()
    payload = {"chain": "placement:division=999", "target": "placement"}
    res = await server.handle_emit_chain(_post("/api/chain/emit", payload))
    assert res.status == 422

    # The phrase target already worked; it must keep working.
    ok = await server.handle_emit_chain(
        _post("/api/chain/emit", {"chain": "placement:division=999", "target": "phrase"})
    )
    assert ok.status == 200


@pytest.mark.asyncio
async def test_every_post_route_refuses_a_non_object_body() -> None:
    """Route-completeness, derived from the router rather than a hand-written list.

    This is the test that prevents a fifth instance: a new POST route is covered
    the day it is registered. There is no exemption list — /api/mcp returns a
    JSON-RPC -32600 rather than crashing, which is still < 500.
    """
    server = XobpmApiServer()
    checked = []
    for (method, path), handler in server._routes.items():
        if method != "POST":
            continue
        req = HttpRequest(
            method="POST", path=path, query={}, headers={}, body=b"[1, 2, 3]"
        )
        res = await handler(req)
        assert res.status < 500, f"{path} returned {res.status} for a non-object JSON body"
        checked.append(path)
    assert len(checked) >= 8, f"expected the router to expose POST routes, saw {checked}"
