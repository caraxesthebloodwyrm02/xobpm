"""Unit tests for xobpm CLI rise and fall commands."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from xobpm import cli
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

    def test_cli_fall_json_and_clean_cache(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # Redirect the sweep at the workspace root, NOT by mocking rmtree.
        # The XOBPM_WORKSPACE env override was removed in 2026-08-25
        # (audit Bypass B), so we monkeypatch workspace_root in the cli
        # module directly. Both workspace_root() and is_inside_workspace()
        # read the same patched callable, so the sweep and its
        # containment check stay consistent. Without this the test prunes
        # every __pycache__ under the real checkout — measured at 115
        # directories, 112 of them inside .venv.
        monkeypatch.setattr(cli, "workspace_root", lambda: tmp_path)
        doomed = tmp_path / "pkg" / "__pycache__"
        doomed.mkdir(parents=True)
        (doomed / "m.cpython-313.pyc").write_bytes(b"\x00")

        exit_code = main(["fall", "--skip-tests", "--clean-cache", "--json"])
        assert exit_code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["status"] == "resting"
        assert data["scope"] == "fall"
        assert len(data["steps"]) == 5
        assert any("Cache cleaned" in s["detail"] for s in data["steps"])
        # Prove the branch actually swept, rather than reporting a vacuous zero.
        reclaim = next(s for s in data["steps"] if s["name"] == "resource_reclaim")
        assert reclaim["detail"] == "Cache cleaned: 1 __pycache__ directories pruned"
        assert not doomed.exists()

    def test_cli_fall_reports_failure_when_a_probe_fails(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A wind-down report that cannot go red is not a verification instrument."""

        def fake_run(argv, **kwargs):  # noqa: ANN001, ANN003
            # Fail the linter probe; let the git scan succeed.
            if "ruff" in argv:
                return subprocess.CompletedProcess(argv, 1, stdout="E501 line too long", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(cli.subprocess, "run", fake_run)
        exit_code = main(["fall", "--json"])
        assert exit_code != 0

        data = json.loads(capsys.readouterr().out)
        assert data["status"] == "degraded"
        quality = next(s for s in data["steps"] if s["name"] == "quality_verification")
        assert quality["status"] == "failed"
        assert "Linter failed" in quality["detail"]

    def test_cli_fall_passes_when_every_probe_passes(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def fake_run(argv, **kwargs):  # noqa: ANN001, ANN003
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(cli.subprocess, "run", fake_run)
        exit_code = main(["fall", "--json"])
        assert exit_code == 0

        data = json.loads(capsys.readouterr().out)
        assert data["status"] == "resting"
        quality = next(s for s in data["steps"] if s["name"] == "quality_verification")
        assert quality["status"] == "ok"
        assert "Linter passed" in quality["detail"]
        assert "Tests passed" in quality["detail"]

    def test_cli_fall_marks_git_scan_failed_when_git_is_unavailable(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def fake_run(argv, **kwargs):  # noqa: ANN001, ANN003
            if argv and argv[0] == "git":
                raise OSError("git not found")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(cli.subprocess, "run", fake_run)
        exit_code = main(["fall", "--json"])
        assert exit_code != 0

        data = json.loads(capsys.readouterr().out)
        scan = next(s for s in data["steps"] if s["name"] == "git_and_task_scan")
        assert scan["status"] == "failed"
        assert "unavailable" in scan["detail"]

    def test_cli_fall_no_adapt_constraints_skips_step_three(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = main(["fall", "--skip-tests", "--no-adapt-constraints", "--json"])
        assert exit_code == 0

        data = json.loads(capsys.readouterr().out)
        constraints = next(s for s in data["steps"] if s["name"] == "adaptive_constraints")
        assert constraints["status"] == "skipped"
        assert "unadapted" in constraints["detail"]

    def test_cli_help_lists_rise_and_fall(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main(["--help"])
        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "rise" in captured.out
        assert "fall" in captured.out
