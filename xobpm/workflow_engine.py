"""Portable topology checks used by the ``xobpm workflow`` command.

The original workspace workflow lived outside this package, so a source
checkout of xobpm could not run its own CLI.  This module preserves the
read-only boundary checks while adapting its health report to the available
scope: a full Series workspace validates every known node; an installed xobpm
validates its own package boundary.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final


@dataclass(frozen=True, slots=True)
class InteractionVerdict:
    """The result of one requested cross-node interaction."""

    allowed: bool
    status_code: int
    rule_id: str
    message: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Node:
    """A node and the channels it permits inbound."""

    name: str
    path: Path
    inbound: tuple[str, ...]


_INBOUND: Final[dict[str, tuple[str, ...]]] = {
    "galvastron": ("xobpm:subprocess", "operator"),
    "mangrove": ("xobpm:subprocess", "mcp:apparat"),
    "xobpm": ("operator", "cli:workflow"),
    "playground": ("operator", "ci:test"),
    "sovereign_vault": ("tls1.3:enclave_report",),
    "daft_punk_dsp": ("xobpm:dsp_adapter",),
}


def workspace_root() -> Path:
    """Return the canonical workspace root (delegates to paths.workspace_root)."""
    from .paths import workspace_root as _canonical_root

    try:
        return _canonical_root()
    except Exception:
        return Path(__file__).resolve().parents[1]


def nodes(root: Path | None = None) -> dict[str, Node]:
    """Return the topology available under *root* without inventing paths."""
    root = root or workspace_root()
    full_workspace = root / "code" / "project" / "repo"
    if not full_workspace.is_dir():
        return {"xobpm": Node("xobpm", root, _INBOUND["xobpm"])}

    return {
        "galvastron": Node("galvastron", full_workspace / "galvastron", _INBOUND["galvastron"]),
        "mangrove": Node("mangrove", full_workspace / "mangrove", _INBOUND["mangrove"]),
        "xobpm": Node("xobpm", full_workspace / "xobpm", _INBOUND["xobpm"]),
        "playground": Node("playground", root / "white_wing" / "school" / "playground", _INBOUND["playground"]),
        "sovereign_vault": Node("sovereign_vault", root / "src" / "silver" / "vault", _INBOUND["sovereign_vault"]),
        "daft_punk_dsp": Node("daft_punk_dsp", root / "data" / "assets" / "daft_punk", _INBOUND["daft_punk_dsp"]),
    }


def evaluate_interaction(source: str, target: str, channel: str) -> InteractionVerdict:
    """Check a declared channel without performing an interaction."""
    inbound = _INBOUND.get(target)
    if inbound is None:
        return InteractionVerdict(False, 2, "tree_topology_unknown_node", f"Unknown target node: {target}")
    if channel == "python_import" and source != target:
        return InteractionVerdict(
            False,
            2,
            "tree_no_cross_imports",
            f"Cross-package Python import between '{source}' and '{target}' is prohibited.",
        )
    # Allow either bare channel or qualified source:channel, but not wildcard prefix
    qualified = f"{source}:{channel}"
    allowed = (channel in inbound) or (qualified in inbound)
    if not allowed:
        return InteractionVerdict(
            False,
            2,
            "tree_channel_denied",
            f"Inbound channel '{channel}' from '{source}' to '{target}' is not permitted.",
        )
    return InteractionVerdict(
        True,
        0,
        "tree_channel_approved",
        f"Topology interaction approved: {source} --({channel})--> {target}",
    )


def run_ecosystem_sweep(smoothing: float = 0.75) -> dict[str, object]:
    """Report the available topology and never mutate its filesystem state."""
    report_nodes = nodes()
    reports = {
        name: {
            "path": str(node.path),
            "path_verified": node.path.is_dir(),
            "status": "HEALTHY" if node.path.is_dir() else "ATTENTION_REQUIRED",
            "inbound_rules": list(node.inbound),
        }
        for name, node in report_nodes.items()
    }
    return {
        "workflow": "xobpm-topology",
        "ecosystem_healthy": all(node["path_verified"] for node in reports.values()),
        "scope": "series" if len(reports) > 1 else "xobpm",
        "smoothing": max(0.0, min(1.0, smoothing)),
        "reconciled_global_state": {"uv_cache_dir": os.environ.get("UV_CACHE_DIR", "<uv default>")},
        "topology_node_reports": reports,
    }


def main() -> None:
    """Run the topology report or one interaction check as JSON."""
    parser = argparse.ArgumentParser(description="xobpm topology workflow")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--smoothing", type=float, default=0.75)
    parser.add_argument("--check-interaction", nargs=3, metavar=("SRC", "TGT", "CHANNEL"))
    args = parser.parse_args()

    if args.check_interaction:
        verdict = evaluate_interaction(*args.check_interaction)
        payload = verdict.to_dict()
        status = verdict.status_code
    else:
        payload = run_ecosystem_sweep(args.smoothing)
        status = 0 if payload["ecosystem_healthy"] else 1
    print(json.dumps(payload, indent=2) if args.json else payload)
    raise SystemExit(status)


if __name__ == "__main__":
    main()
