"""Tests for scripts.demo_classes.

Pins the demo's output shape so a refactor can't silently drop a section or
break the JSON contract. Style mirrors :mod:`tests.test_local_mcp`.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import scripts.demo_classes as demo  # noqa: E402


@pytest.fixture()
def captured(monkeypatch: pytest.MonkeyPatch):
    """Wire stdout/stderr into StringIO so the demo writes into a buffer.

    Mirrors the writer-seam pattern from xobpm/cli.py and tests/test_local_mcp.py.
    """

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(demo, "stdout", out)
    monkeypatch.setattr(demo, "stderr", err)
    return out, err


class TestHumanOutput:
    def test_main_returns_zero(self, captured: tuple[io.StringIO, io.StringIO]) -> None:
        stdout, _ = captured
        assert demo.main([]) == 0
        text = stdout.getvalue()
        for banner in (
            "=== CLASS SURFACE ===",
            "=== TOOL USAGE ===",
            "=== SPECIAL CHARS ===",
            "=== UI SCOPES ===",
            "=== RECEIPT WALK ===",
            "=== END-TO-END ===",
        ):
            assert banner in text

    def test_human_output_includes_pedal_list_line(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main([])
        text = stdout.getvalue()
        assert "tool=pedal.list" in text

    def test_human_output_includes_classifier_deny(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main([])
        text = stdout.getvalue()
        assert "DENY_UNSAFE" in text


class TestJsonOutput:
    def test_json_keys_are_six_sections(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main(["--json"])
        # --json emits structured output AFTER the human-readable sections.
        # Pick the LAST non-empty JSON block on stdout.
        report = _last_json(stdout.getvalue())
        assert set(report["sections"]) == {
            "classes", "tools", "chars", "ui", "receipts", "e2e",
        }

    def test_json_tools_has_ten_entries(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main(["--json"])
        report = _last_json(stdout.getvalue())
        tools = report["sections"]["tools"]["tools"]
        assert isinstance(tools, list)
        assert len(tools) == 10
        for entry in tools:
            assert "tool" in entry
            assert "status" in entry


class TestSectionFilter:
    def test_section_filter_only_emits_one_section(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main(["--section", "tools", "--json"])
        report = _last_json(stdout.getvalue())
        assert set(report["sections"]) == {"tools"}


class TestE2EThroughLoopRun:
    def test_e2e_section_returns_receipts(
        self, captured: tuple[io.StringIO, io.StringIO]
    ) -> None:
        stdout, _ = captured
        demo.main(["--section", "e2e", "--json"])
        report = _last_json(stdout.getvalue())
        e2e = report["sections"]["e2e"]
        result = e2e["result"]
        assert "receipts" in result
        assert len(result["receipts"]) >= 1
        tool_names = {receipt.get("tool") for receipt in result["receipts"]}
        assert {"pedal.list", "policy.classify"} <= tool_names


def _last_json(blob: str) -> dict:
    """Parse the trailing JSON document in ``blob``.

    The demo prints human-readable sections first, then the JSON report when
    ``--json`` is set. The trailing ``}`` of that document is the very last
    non-empty character of stdout; we scan backwards from there to find the
    matching opener, then parse the substring once.
    """

    # The trailing newline is mandatory in the demo's output. Strip a single
    # trailing newline if present so we don't skip past the document closer.
    if blob.endswith("\n"):
        end = len(blob) - 1
    else:
        end = len(blob)

    while end > 0 and blob[end - 1] in " \t\r\n":
        end -= 1

    if end == 0 or blob[end - 1] != "}":
        raise AssertionError(f"no trailing JSON document in:\n{blob[-200:]}")

    # Walk backwards counting brace depth to find the matching opener.
    depth = 0
    start = end
    for index in range(end - 1, -1, -1):
        char = blob[index]
        if char == "}":
            depth += 1
        elif char == "{":
            depth -= 1
            if depth == 0:
                start = index
                break
    if depth != 0:
        raise AssertionError(f"unbalanced JSON braces in:\n{blob[-200:]}")

    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(blob[start:end])
    if not isinstance(obj, dict):
        raise AssertionError(f"trailing JSON is not an object: {type(obj).__name__}")
    return obj
