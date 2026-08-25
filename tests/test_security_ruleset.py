"""Security ruleset verification.

Asserts the six invariants encoded in .agents/rules/security_permissions.md and
.agents/config.json. These tests complement test_safety.py (which tests the
execute/emit split in isolation) by verifying the workspace boundary, the
agent-discovery config, and the absence of shell=True at the source level.

Run with:
    unset VIRTUAL_ENV && export UV_CACHE_DIR=/tmp/uv-cache
    uv run python -m pytest tests/test_security_ruleset.py -v
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]  # .../code/project/repo/xobpm
AGENTS_CONFIG = REPO / ".agents" / "config.json"
SECURITY_RULES = REPO / ".agents" / "rules" / "security_permissions.md"


# ---------------------------------------------------------------------------
# Workspace boundary
# ---------------------------------------------------------------------------


def test_workspace_boundary_rejects_outside_path() -> None:
    """is_inside_workspace() must return False for paths outside the workspace root.

    workspace_root() walks up from xobpm/__init__.py looking for a directory that
    contains both CLAUDE.md and code/project/repo/. On this machine that resolves
    to /home/cable/series — the full series workspace, not the xobpm package alone.
    Sibling repos (galvastron, mangrove, playground) ARE under that root and will
    correctly return True from is_inside_workspace(). The meaningful security boundary
    is system paths and paths outside the series tree entirely.
    """
    from xobpm.paths import is_inside_workspace, workspace_root

    root = workspace_root()

    outside = [
        Path("/etc/passwd"),
        Path("/bin/sh"),
        Path("/tmp/outside-workspace-script"),  # noqa: S108
        Path("/usr/local/bin/python3"),
        Path("/root/.ssh/id_rsa"),
        root.parent / "other_project" / "hack.py",   # parent of series root
    ]
    for p in outside:
        assert not is_inside_workspace(p), (
            f"is_inside_workspace({p}) should be False but was True "
            f"(workspace root is {root})"
        )


def test_workspace_boundary_accepts_inside_path() -> None:
    """is_inside_workspace() must return True for paths inside xobpm."""
    from xobpm.paths import is_inside_workspace

    inside = [
        REPO / "xobpm" / "run.py",
        REPO / "tests" / "test_safety.py",
        REPO / "boards" / "automation.toml",
    ]
    for p in inside:
        # Only assert for paths that actually exist; the boundary check is
        # purely path-based and does not require the file to exist, but using
        # real paths guards against a typo in this test itself.
        assert p.exists(), f"Test setup error: {p} does not exist"
        assert is_inside_workspace(p), (
            f"is_inside_workspace({p}) should be True but was False"
        )


# ---------------------------------------------------------------------------
# Executor: argv outside workspace
# ---------------------------------------------------------------------------


def test_argv_outside_workspace_refused_by_runner() -> None:
    """run_frames refuses an ArgvBinding whose executable resolves outside the workspace."""
    from xobpm.binding import ArgvBinding
    from xobpm.board import Board
    from xobpm.pedal import Pedal, Rack
    from xobpm.run import run_frames

    r = Rack()
    r.add(
        Pedal(
            name="escape",
            binding=ArgvBinding(argv=("/bin/echo", "hello"), mutates=False),
        )
    )
    board = Board.from_chain("b", "escape")
    results = run_frames(board, r, board.resolve(r))
    assert len(results) == 1
    action = results[0].actions[0]
    assert action.status == "failed"
    assert "outside the workspace" in action.detail


# ---------------------------------------------------------------------------
# Source-level: no shell=True anywhere
# ---------------------------------------------------------------------------


def test_no_shell_true_in_run_module() -> None:
    """xobpm/run.py must never use shell=True as a kwarg in a subprocess call."""
    import ast

    source = (REPO / "xobpm" / "run.py").read_text(encoding="utf-8")
    # Use AST rather than string search: the module docstring mentions shell=True
    # to document that it is prohibited — that must not trip the test.
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword):
            if node.arg == "shell" and isinstance(node.value, ast.Constant) and node.value.value is True:
                pytest.fail(
                    f"shell=True found as a keyword argument in xobpm/run.py "
                    f"at line {node.value.lineno} — the argv invariant is broken"
                )


def test_no_shell_true_in_cli() -> None:
    """xobpm/cli.py must never use shell=True as a kwarg in a subprocess call."""
    import ast

    source = (REPO / "xobpm" / "cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword):
            if node.arg == "shell" and isinstance(node.value, ast.Constant) and node.value.value is True:
                pytest.fail(
                    f"shell=True found as a keyword argument in xobpm/cli.py "
                    f"at line {node.value.lineno} — the argv invariant is broken"
                )


# ---------------------------------------------------------------------------
# JSON patches are never applied
# ---------------------------------------------------------------------------


def test_json_patch_never_applied() -> None:
    """JsonBinding actions must never run.

    Under the new model, a JsonBinding pedal is treated as mutating
    (because applying a config patch *is* a write), and so the frame
    defers as a unit with ``actions == []``. The point of the assertion
    is "never executed" — and "the frame never executed" is a stronger
    guarantee than "the action was skipped" (which would have implied
    the frame ran and the action was a no-op).
    """
    from xobpm.binding import JsonBinding
    from xobpm.board import Board
    from xobpm.knob import Knob
    from xobpm.pedal import Pedal, Rack
    from xobpm.run import run_frames

    r = Rack()
    r.add(
        Pedal(
            name="patch",
            knobs=(Knob(name="v", kind="int", default=1),),
            binding=JsonBinding(path="x.json", pointers={"v": "/a"}),
        )
    )
    board = Board.from_chain("b", "patch:v=2")
    results = run_frames(board, r, board.resolve(r))
    assert results[0].status == "deferred"
    assert results[0].actions == []


# ---------------------------------------------------------------------------
# .agents/config.json — network policy
# ---------------------------------------------------------------------------


def test_network_policy_encodes_loopback_only() -> None:
    """.agents/config.json must specify deny-by-default with loopback-only hosts."""
    assert AGENTS_CONFIG.exists(), (
        f".agents/config.json not found at {AGENTS_CONFIG}; "
        "run the installation step first"
    )
    cfg = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))
    net = cfg["antigravity.permissions"]["networkAccess"]
    assert net["defaultPolicy"] == "deny", (
        f"networkAccess.defaultPolicy must be 'deny', got {net['defaultPolicy']!r}"
    )
    assert set(net["allowedHosts"]) == {"127.0.0.1", "localhost"}, (
        f"networkAccess.allowedHosts must be exactly {{127.0.0.1, localhost}}, "
        f"got {net['allowedHosts']}"
    )
    assert "0.0.0.0" in net["deniedHosts"], (  # noqa: S104
        "0.0.0.0 must be in networkAccess.deniedHosts"
    )


# ---------------------------------------------------------------------------
# .agents/config.json — MCP deny list
# ---------------------------------------------------------------------------


def test_mcp_deny_list_covers_reset() -> None:
    """.agents/config.json must deny reset_apparat_processor on the apparat server."""
    assert AGENTS_CONFIG.exists(), (
        f".agents/config.json not found at {AGENTS_CONFIG}; "
        "run the installation step first"
    )
    cfg = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))
    denied = cfg["antigravity.mcp"]["serverPermissions"]["apparat"]["deniedTools"]
    assert "reset_apparat_processor" in denied, (
        f"reset_apparat_processor must be in apparat.deniedTools; got {denied}"
    )


# ---------------------------------------------------------------------------
# Security rules file exists
# ---------------------------------------------------------------------------


def test_security_rules_file_exists_and_is_loadable() -> None:
    """.agents/rules/security_permissions.md must exist and be non-empty."""
    assert SECURITY_RULES.exists(), (
        f"Security rules file not found at {SECURITY_RULES}; "
        "run the installation step first"
    )
    content = SECURITY_RULES.read_text(encoding="utf-8")
    assert len(content) > 100, (
        "Security rules file is suspiciously short; it may have been truncated"
    )
    # Spot-check that the main sections are present
    for section in ("File Access Rules", "Network Access Rules", "Terminal Command Rules", "MCP Tool Permissions"):
        assert section in content, (
            f"Expected section {section!r} not found in security_permissions.md"
        )


def test_local_export_and_variable_prefixing_denied_in_config_and_rules() -> None:
    """Config files and security rules markdown must explicitly encode deny rules for .local exports and variable prefixing."""
    cfg = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))
    denied_cmds = cfg["antigravity.permissions"]["terminal"]["deniedCommands"]
    guardrails = cfg["antigravity.permissions"]["terminal"]["guardrails"]

    assert any("local" in pat for pat in denied_cmds)
    assert any("A-Za-z" in pat for pat in denied_cmds)
    assert guardrails["allowLocalExports"] is False
    assert guardrails["allowVariablePrefixing"] is False
    assert guardrails["allowShellRedirection"] is False
    assert guardrails["allowShellWildcards"] is False

    rules_text = SECURITY_RULES.read_text(encoding="utf-8")
    assert ".local export" in rules_text or ".env.local" in rules_text
    assert "variable prefixing" in rules_text or "inline variable" in rules_text

    claude_settings = REPO / ".claude" / "settings.local.json"
    if claude_settings.exists():
        c_cfg = json.loads(claude_settings.read_text(encoding="utf-8"))
        c_denied = c_cfg.get("permissions", {}).get("deniedCommands", [])
        assert any("local" in pat for pat in c_denied)
