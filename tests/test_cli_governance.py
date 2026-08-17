"""
Unit test suite for xobpm CLI governance, HITL, and PipeWire commands
=====================================================================
"""

import json

import pytest

from xobpm.cli import main


class TestCliGovernanceCommands:
    """Validates CLI invocation of governance, hitl, rollback, and pipewire commands."""

    def test_cli_governance_matrix(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["governance", "--json"])
        assert exit_code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "allow_rate" in data
        assert "total_calls" in data

    def test_cli_pipewire_failover_and_restore(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code_fo = main(["pipewire", "--mode", "failover"])
        assert exit_code_fo == 0
        captured_fo = capsys.readouterr()
        assert "pw-link" in captured_fo.out
        assert "-d" in captured_fo.out

        exit_code_res = main(["pipewire", "--mode", "restore"])
        assert exit_code_res == 0
        captured_res = capsys.readouterr()
        assert "pw-link" in captured_res.out

    def test_cli_hitl_status(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = main(["hitl", "--action", "status"])
        assert exit_code == 0
        captured = capsys.readouterr()
        assert "Pending HITL Tasks" in captured.out
