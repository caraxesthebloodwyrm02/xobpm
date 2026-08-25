#!/usr/bin/env python3
"""theme_probe.py — measure a codebase's theme surface in three dimensions.

The instrument the `theme-migration` skill specifies. Converts "does this feel
cohesive" into numbers, so a theme/rename migration can be verified rather than
asserted.

    length <path>...     1D — bytes, lines, chars, longest line, token/selector
                              /literal counts per file.
    range  [--css PATH]  2D — every declared token resolved to concrete sRGB,
                              plus undeclared refs, orphans, escaped literals,
                              and a WCAG contrast matrix over pairs that
                              provably co-occur.
    depth  <symbol>      3D — hop-by-hop reference chase until the frontier goes
                              quiet. Emits {depth, tail, predelay, per_hop}.

Conventions (workspace `system/probes/` contract):
  * One JSON record per invocation, on stdout.
  * Anything not measurable is reported in `unmeasured` WITH A REASON —
    never guessed, never silently omitted.
  * Deterministic. No network. No writes outside stdout.

Exit: 0 measured clean | 2 bad input | 3 measured, but something is unmeasured.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSS = REPO_ROOT / "xobpm" / "studio" / "studio.css"

# Directories never worth walking; keeps `depth` deterministic and fast.
SKIP_DIRS = frozenset(
    {".git", ".venv", "node_modules", "__pycache__", ".ruff_cache", ".pytest_cache",
     "test_env", ".mypy_cache", "htmlcov", "scratch"}
)
TEXT_SUFFIXES = frozenset({".py", ".js", ".css", ".html", ".toml", ".md", ".json", ".sh"})

MAX_HOPS = 6

# Containers whose background is declared outright, so a `color` in a rule
# nested inside one has a provable pairing. Anything outside this map is
# reported unmeasured rather than assumed — CSS ancestry is not derivable from
# the stylesheet alone.
CONTAINERS: dict[str, str] = {
    "body": "--sr-bg",
    ".pedal": "--sr-surface",
    ".transport": "__transport_bg",
    ".output-pane": "--sunrise-night",
    ".timeline-pane": "--sunrise-night",
    ".timeline-track-wrap": "__track_bg",
}


class ProbeError(Exception):
    """A user-triggerable error. Becomes a clean JSON message, never a traceback."""


# ---------------------------------------------------------------------------
# Path handling
# ---------------------------------------------------------------------------


def resolve_inside_repo(raw: str) -> Path:
    """Resolve ``raw`` and refuse anything outside the repository.

    Mirrors ``xobpm.paths.is_inside_workspace``: a probe that will read a file
    named on the command line must not be a way to read arbitrary host files.
    ``..`` cannot escape — the path is fully resolved before comparison.
    """
    try:
        candidate = Path(raw).expanduser().resolve()
    except (OSError, RuntimeError) as exc:  # RuntimeError: symlink loop
        raise ProbeError(f"cannot resolve path {raw!r}: {exc}") from exc
    if candidate != REPO_ROOT and REPO_ROOT not in candidate.parents:
        raise ProbeError(f"path is outside the repository, refused: {raw!r}")
    if not candidate.exists():
        raise ProbeError(f"no such file: {raw!r}")
    if not candidate.is_file():
        raise ProbeError(f"not a regular file: {raw!r}")
    return candidate


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ProbeError(f"not utf-8 decodable: {path.relative_to(REPO_ROOT)} ({exc.reason})") from exc
    except OSError as exc:
        raise ProbeError(f"cannot read {path.relative_to(REPO_ROOT)}: {exc}") from exc


def walk_repo() -> list[Path]:
    out: list[Path] = []
    for p in REPO_ROOT.rglob("*"):
        if not p.is_file() or p.suffix not in TEXT_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(REPO_ROOT).parts):
            continue
        out.append(p)
    return sorted(out)


# ---------------------------------------------------------------------------
# Colour
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RGBA:
    r: float
    g: float
    b: float
    a: float = 1.0

    def hex(self) -> str:
        return f"#{round(self.r * 255):02X}{round(self.g * 255):02X}{round(self.b * 255):02X}"


TRANSPARENT = RGBA(0.0, 0.0, 0.0, 0.0)

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB_RE = re.compile(r"^rgba?\(([^)]*)\)$", re.I)


def parse_color(text: str) -> RGBA:
    """Parse a CSS colour literal. Raises ProbeError for anything unsupported."""
    s = text.strip()
    if s.lower() == "transparent":
        return TRANSPARENT
    if _HEX_RE.match(s):
        h = s[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        vals = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
        return RGBA(vals[0], vals[1], vals[2], vals[3] if len(vals) == 4 else 1.0)
    m = _RGB_RE.match(s)
    if m:
        parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
        if len(parts) not in (3, 4):
            raise ProbeError(f"malformed rgb() colour: {text!r}")
        nums: list[float] = []
        for i, p in enumerate(parts):
            if p.endswith("%"):
                nums.append(float(p[:-1]) / 100)
            else:
                nums.append(float(p) / 255 if i < 3 else float(p))
        return RGBA(nums[0], nums[1], nums[2], nums[3] if len(nums) == 4 else 1.0)
    raise ProbeError(f"unsupported colour syntax: {text!r}")


def mix_srgb(c1: RGBA, pct: float, c2: RGBA) -> RGBA:
    """CSS ``color-mix(in srgb, c1 pct%, c2)`` — premultiplied, per spec."""
    w1 = pct / 100.0
    w2 = 1.0 - w1
    a = c1.a * w1 + c2.a * w2
    if a == 0:
        return TRANSPARENT
    return RGBA(
        (c1.r * c1.a * w1 + c2.r * c2.a * w2) / a,
        (c1.g * c1.a * w1 + c2.g * c2.a * w2) / a,
        (c1.b * c1.a * w1 + c2.b * c2.a * w2) / a,
        a,
    )


def composite(fg: RGBA, bg: RGBA) -> RGBA:
    """Flatten a translucent colour over an opaque backdrop."""
    if fg.a >= 1.0:
        return fg
    a = fg.a
    return RGBA(
        fg.r * a + bg.r * (1 - a),
        fg.g * a + bg.g * (1 - a),
        fg.b * a + bg.b * (1 - a),
        1.0,
    )


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(c: RGBA) -> float:
    return 0.2126 * _lin(c.r) + 0.7152 * _lin(c.g) + 0.0722 * _lin(c.b)


def contrast(fg: RGBA, bg: RGBA) -> float:
    f, b = luminance(fg), luminance(bg)
    lo, hi = sorted((f, b))
    return round((hi + 0.05) / (lo + 0.05), 2)


def lstar(c: RGBA) -> float:
    """CIE L* — perceptual lightness, 0..100. Range/spread live here, not in hex."""
    y = luminance(c)
    v = y ** (1 / 3) * 116 - 16 if y > 216 / 24389 else y * 24389 / 27
    return round(v, 1)


# ---------------------------------------------------------------------------
# CSS token graph
# ---------------------------------------------------------------------------

_DECL_RE = re.compile(r"^\s*(--[\w-]+)\s*:\s*(.+?);", re.M)
_VAR_REF_RE = re.compile(r"var\(\s*(--[\w-]+)")
_MIX_RE = re.compile(r"color-mix\(\s*in\s+srgb\s*,\s*(.+)\)\s*$", re.I | re.S)
_LITERAL_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)")


@dataclass
class TokenGraph:
    declarations: dict[str, str] = field(default_factory=dict)
    root_block: tuple[int, int] = (0, 0)
    unmeasured: list[str] = field(default_factory=list)

    def resolve(self, name: str, _seen: frozenset[str] = frozenset()) -> RGBA:
        if name in _seen:
            raise ProbeError(f"cyclic token reference at {name}")
        if name not in self.declarations:
            raise ProbeError(f"undeclared token {name}")
        return self._value(self.declarations[name], _seen | {name})

    def _value(self, expr: str, seen: frozenset[str]) -> RGBA:
        e = expr.strip()
        m = _VAR_REF_RE.match(e)
        if m and e.endswith(")") and e.count("var(") == 1 and not e.lower().startswith("color-mix"):
            return self.resolve(m.group(1), seen)
        mm = _MIX_RE.match(e)
        if mm:
            return self._mix(mm.group(1), seen)
        return parse_color(e)

    def _mix(self, inner: str, seen: frozenset[str]) -> RGBA:
        parts = _split_top_level(inner)
        if len(parts) != 2:
            raise ProbeError(f"color-mix with {len(parts)} arguments, expected 2: {inner!r}")
        pm = re.search(r"([\d.]+)%\s*$", parts[0])
        if not pm:
            raise ProbeError(f"color-mix first argument carries no percentage: {parts[0]!r}")
        pct = float(pm.group(1))
        c1 = self._value(parts[0][: pm.start()].strip(), seen)
        c2 = self._value(parts[1].strip(), seen)
        return mix_srgb(c1, pct, c2)


def _split_top_level(text: str) -> list[str]:
    out: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if buf:
        out.append("".join(buf))
    return [p.strip() for p in out if p.strip()]


def build_graph(css: str) -> TokenGraph:
    g = TokenGraph()
    start = css.find(":root")
    if start == -1:
        g.unmeasured.append("no :root block found; token declarations not locatable")
        return g
    open_brace = css.find("{", start)
    close_brace = css.find("}", open_brace)
    if open_brace == -1 or close_brace == -1:
        g.unmeasured.append(":root block is not brace-balanced; declarations not locatable")
        return g
    g.root_block = (open_brace, close_brace)
    for m in _DECL_RE.finditer(css):
        g.declarations[m.group(1)] = m.group(2).strip()
    return g


# ---------------------------------------------------------------------------
# Subcommand: length (1D)
# ---------------------------------------------------------------------------


def cmd_length(paths: list[str]) -> tuple[dict[str, Any], int]:
    files: list[dict[str, Any]] = []
    unmeasured: list[str] = []
    for raw in paths:
        try:
            p = resolve_inside_repo(raw)
            text = read_text(p)
        except ProbeError as exc:
            unmeasured.append(str(exc))
            continue
        lines = text.splitlines()
        files.append(
            {
                "path": str(p.relative_to(REPO_ROOT)),
                "bytes": len(text.encode("utf-8")),
                "lines": len(lines),
                "chars": len(text),
                "longest_line": max((len(x) for x in lines), default=0),
                "tokens_declared": len(_DECL_RE.findall(text)),
                "var_refs": len(_VAR_REF_RE.findall(text)),
                "colour_literals": len(_LITERAL_RE.findall(text)),
                "selectors": len(
                    {m for m in re.findall(r"^\s*([.#][\w-]+)", text, re.M)}
                ),
            }
        )
    rec = {"probe": "length", "dimension": 1, "files": files, "unmeasured": unmeasured}
    return rec, (3 if unmeasured else 0)


# ---------------------------------------------------------------------------
# Subcommand: range (2D)
# ---------------------------------------------------------------------------


def cmd_range(css_path: str | None, floor: float) -> tuple[dict[str, Any], int]:
    p = resolve_inside_repo(css_path) if css_path else DEFAULT_CSS
    css = read_text(p)
    g = build_graph(css)
    unmeasured = list(g.unmeasured)

    resolved: dict[str, dict[str, Any]] = {}
    non_colour: dict[str, str] = {}
    for name, raw in g.declarations.items():
        try:
            c = g.resolve(name)
        except ProbeError as exc:
            # A token that is deliberately not a colour (--angle: -135deg) is a
            # measured fact, not a measurement failure. Only classify as
            # unmeasured when the value *reaches for* a colour and we could not
            # follow it — otherwise `unmeasured` fills with noise and stops
            # being read, which defeats the whole convention.
            if _VAR_REF_RE.search(raw) or "color-mix" in raw.lower():
                unmeasured.append(f"token {name}: {exc}")
            else:
                non_colour[name] = raw
            continue
        resolved[name] = {"hex": c.hex(), "alpha": round(c.a, 3), "lstar": lstar(c)}

    all_refs = set(_VAR_REF_RE.findall(css))
    undeclared = sorted(all_refs - set(g.declarations))
    orphans = sorted(set(g.declarations) - all_refs)

    ob, cb = g.root_block
    outside = css[:ob] + css[cb:]
    escaped = sorted({m.group(0) for m in _LITERAL_RE.finditer(outside)})

    pairs, pair_unmeasured = _contrast_pairs(css, g, floor)
    unmeasured.extend(pair_unmeasured)

    lstars = [v["lstar"] for v in resolved.values() if v["alpha"] >= 1.0]
    rec = {
        "probe": "range",
        "dimension": 2,
        "css": str(p.relative_to(REPO_ROOT)),
        "tokens": resolved,
        "non_colour_tokens": non_colour,
        "token_count": len(g.declarations),
        "lstar_extent": (
            {"min": min(lstars), "max": max(lstars), "span": round(max(lstars) - min(lstars), 1)}
            if lstars
            else None
        ),
        "undeclared_refs": undeclared,
        "orphan_tokens": orphans,
        "escaped_literals": escaped,
        "contrast_floor": floor,
        "contrast_pairs": pairs,
        "contrast_failures": [x for x in pairs if x["ratio"] < floor],
        "unmeasured": unmeasured,
    }
    failed = bool(undeclared or rec["contrast_failures"])
    return rec, (3 if unmeasured or failed else 0)


_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)


def _container_bg(g: TokenGraph, key: str, css: str) -> RGBA | None:
    """Resolve a container background, including the two computed ones."""
    if key == "__transport_bg":
        return _rule_value(css, ".transport", "background", g)
    if key == "__track_bg":
        return _rule_value(css, ".timeline-track-wrap", "background", g)
    try:
        return g.resolve(key)
    except ProbeError:
        return None


def _rule_value(css: str, selector: str, prop: str, g: TokenGraph) -> RGBA | None:
    for m in _RULE_RE.finditer(css):
        sels = [s.strip() for s in m.group(1).split(",")]
        if selector not in sels:
            continue
        pm = re.search(rf"(?<![\w-]){re.escape(prop)}\s*:\s*(.+?);", m.group(2), re.S)
        if pm:
            try:
                return g._value(pm.group(1).strip(), frozenset())
            except ProbeError:
                return None
    return None


def _contrast_pairs(css: str, g: TokenGraph, floor: float) -> tuple[list[dict[str, Any]], list[str]]:
    """Contrast for pairs that provably co-occur.

    Two provable sources only:
      1. a single rule that sets both ``color`` and ``background``;
      2. a rule that sets ``color`` and whose selector is itself a known
         container in CONTAINERS.

    Every other ``color`` declaration is reported unmeasured — which container
    an arbitrary selector renders inside is not derivable from CSS text alone,
    and guessing is exactly what this probe exists to stop.
    """
    pairs: list[dict[str, Any]] = []
    unmeasured: list[str] = []
    for m in _RULE_RE.finditer(css):
        selector = " ".join(m.group(1).split())
        if selector.startswith(("@", ":root")):
            continue
        body = m.group(2)
        cm = re.search(r"(?<![\w-])color\s*:\s*(.+?);", body, re.S)
        if not cm:
            continue
        bm = re.search(r"(?<![\w-])background(?:-color)?\s*:\s*(.+?);", body, re.S)
        try:
            fg = g._value(cm.group(1).strip(), frozenset())
        except ProbeError as exc:
            unmeasured.append(f"{selector}: colour not resolvable ({exc})")
            continue

        bg: RGBA | None = None
        source = ""
        if bm:
            try:
                bg = g._value(bm.group(1).strip(), frozenset())
                source = "same-rule"
            except ProbeError as exc:
                unmeasured.append(f"{selector}: background not resolvable ({exc})")
                continue
        else:
            key = CONTAINERS.get(selector.split()[0].split(":")[0])
            if key:
                bg = _container_bg(g, key, css)
                source = "container"
        if bg is None:
            unmeasured.append(
                f"{selector}: sets color but its background is not derivable from CSS alone"
            )
            continue
        if bg.a < 1.0:
            unmeasured.append(f"{selector}: background is translucent, backdrop unknown")
            continue
        flat = composite(fg, bg)
        ratio = contrast(flat, bg)
        pairs.append(
            {
                "selector": selector,
                "fg": flat.hex(),
                "bg": bg.hex(),
                "ratio": ratio,
                "source": source,
                "passes": ratio >= floor,
            }
        )
    return pairs, unmeasured


# ---------------------------------------------------------------------------
# Subcommand: depth (3D)
# ---------------------------------------------------------------------------


def _identity_terms(path: Path) -> set[str]:
    """How other files would refer to this one."""
    stem = path.stem
    return {stem} if len(stem) > 2 else set()


def cmd_depth(symbol: str, origin: str | None) -> tuple[dict[str, Any], int]:
    if not symbol.strip():
        raise ProbeError("symbol must be a non-empty string")
    corpus: dict[Path, str] = {}
    unmeasured: list[str] = []
    for p in walk_repo():
        try:
            corpus[p] = read_text(p)
        except ProbeError as exc:
            unmeasured.append(str(exc))

    origin_dir: Path | None = None
    if origin:
        origin_dir = resolve_inside_repo(origin).parent

    frontier = {symbol}
    searched: set[str] = set()
    seen: set[Path] = set()
    per_hop: list[dict[str, Any]] = []
    predelay: int | None = None

    for hop in range(1, MAX_HOPS + 1):
        terms = frontier - searched
        if not terms:
            break
        searched |= terms
        found: set[Path] = set()
        for p, text in corpus.items():
            if any(t in text for t in terms):
                found.add(p)
        new = sorted(found - seen)
        seen |= found
        if origin_dir is not None and predelay is None:
            outside = [p for p in new if p.parent != origin_dir]
            if outside:
                predelay = hop - 1
        per_hop.append(
            {
                "hop": hop,
                "terms": sorted(terms),
                "new_files": [str(p.relative_to(REPO_ROOT)) for p in new],
                "new_count": len(new),
                "feedback": round(len(new) / max(len(terms), 1), 2),
            }
        )
        if not new:
            break
        frontier = set()
        for p in new:
            frontier |= _identity_terms(p)

    hops_with_new = [h for h in per_hop if h["new_count"] > 0]
    rec = {
        "probe": "depth",
        "dimension": 3,
        "symbol": symbol,
        "depth": len(hops_with_new),
        "tail": len(seen),
        "predelay": predelay,
        "hit_max_hops": len(per_hop) >= MAX_HOPS and bool(per_hop[-1]["new_count"]),
        "files": sorted(str(p.relative_to(REPO_ROOT)) for p in seen),
        "per_hop": per_hop,
        "unmeasured": unmeasured,
    }
    return rec, (3 if unmeasured else 0)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="theme_probe.py", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_len = sub.add_parser("length", help="1D: literal counts per file")
    p_len.add_argument("paths", nargs="+")

    p_rng = sub.add_parser("range", help="2D: token graph, contrast matrix")
    p_rng.add_argument("--css", default=None)
    p_rng.add_argument("--floor", type=float, default=4.5, help="WCAG contrast floor")

    p_dep = sub.add_parser("depth", help="3D: reference chase")
    p_dep.add_argument("symbol")
    p_dep.add_argument("--origin", default=None, help="file the symbol is defined in")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "length":
            rec, code = cmd_length(args.paths)
        elif args.cmd == "range":
            rec, code = cmd_range(args.css, args.floor)
        else:
            rec, code = cmd_depth(args.symbol, args.origin)
    except ProbeError as exc:
        json.dump({"probe": args.cmd, "error": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    json.dump(rec, sys.stdout, indent=2, sort_keys=False)
    sys.stdout.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
