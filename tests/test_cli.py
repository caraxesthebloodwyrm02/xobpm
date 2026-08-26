"""CLI dispatch, exit codes, and storage round-trips.

Output is captured through the module-level ``stdout``/``stderr`` seams rather
than the process, matching the convention galvastron's ``cmd/tron`` tests use.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from xobpm import cli
from xobpm.board import Board
from xobpm.patch import Rig, load_rig, render_rig_toml, save_rack, save_rig


@pytest.fixture
def captured(monkeypatch):
    """Swap the CLI's writer seams for buffers."""
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli, "stdout", out)
    monkeypatch.setattr(cli, "stderr", err)
    return out, err


@pytest.fixture
def workflow_available() -> None:
    """Skip workflow CLI checks when the external workflow script is absent."""
    from xobpm.workflow_adapter import run_pipeline_workflow

    report = run_pipeline_workflow()
    if report.get("error") and "not found" in report["error"]:
        pytest.skip("external tree_shaped_workflow.py is not available")
    if report.get("ecosystem_healthy") is False:
        pytest.skip("external workspace topology is not healthy in this checkout")


@pytest.fixture
def rack_file(tmp_path: Path, rack) -> Path:
    path = tmp_path / "rack.json"
    save_rack(rack, path)
    return path


def run(argv: list[str]) -> int:
    return cli.main(argv)


class TestDescribe:
    def test_lists_every_pedal(self, captured, rack_file: Path) -> None:
        out, _ = captured
        assert run(["describe", "--rack", str(rack_file)]) == cli.EXIT_OK
        text = out.getvalue()
        for name in ("eq", "scale", "probe", "germinate"):
            assert name in text

    def test_single_pedal(self, captured, rack_file: Path) -> None:
        out, _ = captured
        assert run(["describe", "--rack", str(rack_file), "eq"]) == cli.EXIT_OK
        assert "master" in out.getvalue()

    def test_json_form_round_trips(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["describe", "--rack", str(rack_file), "--json"])
        payload = json.loads(out.getvalue())
        assert {p["name"] for p in payload["pedals"]} == {"eq", "scale", "probe", "germinate"}

    def test_unknown_pedal_is_bad_input(self, captured, rack_file: Path) -> None:
        _, err = captured
        assert run(["describe", "--rack", str(rack_file), "chorus"]) == cli.EXIT_BAD_INPUT
        assert "no pedal named" in err.getvalue()

    def test_missing_rack_is_bad_input(self, captured, tmp_path: Path) -> None:
        _, err = captured
        assert run(["describe", "--rack", str(tmp_path / "absent.json")]) == cli.EXIT_BAD_INPUT
        assert "xobpm scan" in err.getvalue()


class TestResolve:
    def test_missing_explicit_rack_is_bad_input(self, captured, tmp_path: Path) -> None:
        _, err = captured
        assert run(["resolve", "tweak @reverb", "--rack", str(tmp_path / "absent.json")]) == cli.EXIT_BAD_INPUT
        assert "xobpm scan" in err.getvalue()


class TestFrames:
    def test_reports_the_count(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["frames", "--rack", str(rack_file), "--chain", "eq:master=0~127@8"])
        assert "8 frame(s)" in out.getvalue()

    def test_flags_mutating_boards(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["frames", "--rack", str(rack_file), "--chain", "germinate"])
        assert "mutating" in out.getvalue()

    def test_marks_read_only_boards(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["frames", "--rack", str(rack_file), "--chain", "eq:master=64"])
        assert "read-only" in out.getvalue()

    def test_verbose_lists_frames(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["frames", "--rack", str(rack_file), "--chain", "eq:master=0|127", "-v"])
        assert out.getvalue().count("frame-") == 2

    def test_max_frames_override_is_honoured(self, captured, rack_file: Path) -> None:
        _, err = captured
        code = run(
            [
                "frames",
                "--rack",
                str(rack_file),
                "--chain",
                "eq:master=0~127@20,threshold=0~127@20",
                "--max-frames",
                "10",
            ]
        )
        assert code == cli.EXIT_BAD_INPUT
        assert "400" in err.getvalue()

    def test_no_source_is_bad_input(self, captured, rack_file: Path) -> None:
        _, err = captured
        assert run(["frames", "--rack", str(rack_file)]) == cli.EXIT_BAD_INPUT
        assert "--chain or --rig" in err.getvalue()


class TestEmit:
    def test_default_target_is_plan(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["emit", "--rack", str(rack_file), "--chain", "eq:master=64"])
        assert json.loads(out.getvalue().strip())["board"] == "chain"

    def test_writes_to_a_file(self, captured, rack_file: Path, tmp_path: Path) -> None:
        target = tmp_path / "plan.jsonl"
        run(
            [
                "emit",
                "--rack",
                str(rack_file),
                "--chain",
                "eq:master=0|127",
                "--out",
                str(target),
            ]
        )
        assert len(target.read_text(encoding="utf-8").strip().splitlines()) == 2

    def test_bad_chain_is_bad_input(self, captured, rack_file: Path) -> None:
        _, err = captured
        assert run(["emit", "--rack", str(rack_file), "--chain", "eq:"]) == cli.EXIT_BAD_INPUT
        assert "malformed" in err.getvalue()


class TestRun:
    def test_mutating_board_defers_and_exits_three(self, captured, rack_file: Path) -> None:
        out, err = captured
        assert run(["run", "--rack", str(rack_file), "--chain", "germinate"]) == cli.EXIT_ALL_DEFERRED
        assert "deferred" in out.getvalue()
        assert "0 executed, 1 deferred" in err.getvalue()

    def test_read_only_board_executes(self, captured, rack_file: Path) -> None:
        out, _ = captured
        assert run(["run", "--rack", str(rack_file), "--chain", "scale:1.5"]) == cli.EXIT_OK
        assert "executed" in out.getvalue()

    def test_json_output_is_one_object_per_frame(self, captured, rack_file: Path) -> None:
        out, _ = captured
        run(["run", "--rack", str(rack_file), "--chain", "scale:1.0|2.0", "--json"])
        lines = out.getvalue().strip().splitlines()
        assert len(lines) == 2
        assert json.loads(lines[0])["status"] == "executed"


class TestScan:
    def test_unknown_catalog_is_bad_input(self, captured, tmp_path: Path) -> None:
        _, err = captured
        code = run(["scan", "fuzzbox", "--out", str(tmp_path / "r.json")])
        assert code == cli.EXIT_BAD_INPUT
        assert "unknown catalog" in err.getvalue()


class TestStorage:
    def test_rig_toml_round_trips(self, tmp_path: Path) -> None:
        rig = Rig(
            name="test",
            doc="a rig",
            boards=(
                Board.from_chain("one", "eq:master=0~127@4", doc="sweep"),
                Board.from_chain("two", "scale:1.5", max_frames=9),
            ),
        )
        path = tmp_path / "rig.toml"
        save_rig(rig, path)
        again = load_rig(path)
        assert again.name == "test"
        assert again.names() == ["one", "two"]
        assert again.board("one").render_chain() == "eq:master=0~127@4"
        assert again.board("two").max_frames == 9

    def test_toml_strings_are_escaped(self) -> None:
        rig = Rig(name='has "quotes"', boards=(Board.from_chain("b", "x"),))
        assert '\\"quotes\\"' in render_rig_toml(rig)

    def test_missing_rig_file_is_reported(self, tmp_path: Path) -> None:
        from xobpm.patch import PatchError

        with pytest.raises(PatchError, match="no such rig file"):
            load_rig(tmp_path / "absent.toml")

    def test_malformed_toml_is_reported(self, tmp_path: Path) -> None:
        from xobpm.patch import PatchError

        path = tmp_path / "bad.toml"
        path.write_text("rig = [unclosed\n", encoding="utf-8")
        with pytest.raises(PatchError, match="malformed TOML"):
            load_rig(path)

    def test_rig_without_boards_is_refused(self, tmp_path: Path) -> None:
        from xobpm.patch import PatchError

        path = tmp_path / "empty.toml"
        path.write_text('rig = "x"\n', encoding="utf-8")
        with pytest.raises(PatchError, match="no \\[\\[board\\]\\]"):
            load_rig(path)

    def test_unknown_board_names_the_alternatives(self, tmp_path: Path) -> None:
        from xobpm.patch import PatchError

        rig = Rig(name="r", boards=(Board.from_chain("one", "x"),))
        with pytest.raises(PatchError, match="has: one"):
            rig.board("two")


class TestShippedBoards:
    """The boards in boards/ must stay parseable as the DSL evolves."""

    @pytest.mark.parametrize("name", ["health.toml", "apparat.toml"])
    def test_shipped_rigs_load(self, name: str) -> None:
        path = Path(__file__).parent.parent / "boards" / name
        rig = load_rig(path)
        assert rig.boards
        for board in rig.boards:
            assert board.render_chain()


class TestWorkflowCommand:
    """Validate workflow CLI parsing, state shaping, and interaction checks."""

    def test_workflow_sweep_json(self, captured, workflow_available) -> None:
        out, _ = captured
        code = run(["workflow", "--json", "--smoothing", "0.5"])
        assert code == cli.EXIT_OK
        data = json.loads(out.getvalue())
        assert data.get("ecosystem_healthy") is True
        assert "reconciled_global_state" in data

    def test_workflow_interaction_check(self, captured, workflow_available) -> None:
        out, _ = captured
        code = run(["workflow", "--check-interaction", "xobpm", "mangrove", "subprocess", "--json"])
        assert code == cli.EXIT_OK
        data = json.loads(out.getvalue())
        assert data.get("allowed") is True

    def test_workflow_forbidden_interaction_check(self, captured, workflow_available) -> None:
        out, _ = captured
        code = run(["workflow", "--check-interaction", "xobpm", "mangrove", "python_import", "--json"])
        assert code == cli.EXIT_BAD_INPUT or code == cli.EXIT_INTERNAL_FAIL
        data = json.loads(out.getvalue())
        assert data.get("allowed") is False


class TestCliEnvVars:
    """Validate standard flag > env var > default precedence in parser construction."""

    def test_serve_parser_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("XOBPM_HOST", raising=False)
        monkeypatch.delenv("XOBPM_PORT", raising=False)
        parser = cli.build_parser()
        args = parser.parse_args(["serve"])
        assert args.host == "127.0.0.1"
        assert args.port == 8080

    def test_serve_parser_env_var_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XOBPM_HOST", "127.0.0.2")
        monkeypatch.setenv("XOBPM_PORT", "9090")
        parser = cli.build_parser()
        args = parser.parse_args(["serve"])
        assert args.host == "127.0.0.2"
        assert args.port == 9090

    def test_serve_parser_explicit_flag_beats_env_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XOBPM_HOST", "127.0.0.2")
        monkeypatch.setenv("XOBPM_PORT", "9090")
        parser = cli.build_parser()
        args = parser.parse_args(["serve", "--host", "127.0.0.3", "--port", "9191"])
        assert args.host == "127.0.0.3"
        assert args.port == 9191

    def test_mcp_parser_defaults_and_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XOBPM_PORT", "8888")
        parser = cli.build_parser()
        args = parser.parse_args(["mcp", "--sse"])
        assert args.port == 8888
        assert args.sse is True
