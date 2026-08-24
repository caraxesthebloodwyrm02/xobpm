"""Unit tests for xobpm CLI rise and fall commands."""

from __future__ import annotations

import json

import pytest

from xobpm.cli import main


class TestCliRiseAndFall:
    """Validates CLI invocation of rise (dev init) and fall (session wind-down/recharge) commands."""

    def test_cli_rise_check_only(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["rise", "--check-only"])
        assert exit_code == 0
        captured = capsys.readouterr()
        assert "[RISE]" in captured.out
        assert "environment_check" in captured.out
        assert "Dev environment initialized and ready" in captured.out

    def test_cli_rise_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["rise", "--check-only", "--json"])
        assert exit_code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["status"] == "ready"
        assert data["scope"] == "rise"
        assert len(data["steps"]) == 5

    def test_cli_fall_basic(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["fall", "--skip-tests"])
        assert exit_code == 0
        captured = capsys.readouterr()
        assert "[FALL]" in captured.out
        assert "quiescent_recharge_mode" in captured.out
        assert "Session closed cleanly" in captured.out

    def test_cli_fall_json_and_clean_cache(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["fall", "--skip-tests", "--clean-cache", "--json"])
        assert exit_code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["status"] == "resting"
        assert data["scope"] == "fall"
        assert len(data["steps"]) == 5
        assert any("Cache cleaned" in s["detail"] for s in data["steps"])

    def test_cli_help_lists_rise_and_fall(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main(["--help"])
        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "rise" in captured.out
        assert "fall" in captured.out
