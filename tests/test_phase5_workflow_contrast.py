"""Phase 5 — workflow_engine 66% + adapter 71% (5 of 2-1-5-3-7)."""

from __future__ import annotations

import sys

import pytest

from xobpm import workflow_engine
from xobpm.workflow_adapter import run_pipeline_workflow


def test_nodes_fallback_no_workspace(tmp_path, monkeypatch):
    # covers workflow_engine.py:54-59 fallback when workspace_root raises, 62-67 fallback dict
    monkeypatch.setattr(workflow_engine, "workspace_root", lambda: (_ for _ in ()).throw(Exception("boom")))
    # also ensure nodes with root param returns fallback
    nodes = workflow_engine.nodes(root=tmp_path)
    assert "xobpm" in nodes
    assert nodes["xobpm"].name == "xobpm"


def test_evaluate_unknown_node():
    # 83 tree_topology_unknown_node
    v = workflow_engine.evaluate_interaction("xobpm", "unknown_node_xyz", "anything")
    assert v.allowed is False
    assert v.rule_id == "tree_topology_unknown_node"


def test_run_ecosystem_sweep_variants(tmp_path, monkeypatch):
    # covers 69 playground/sovereign Vault paths and 133-147 main branches indirectly via sweep
    monkeypatch.setattr(workflow_engine, "workspace_root", lambda: tmp_path)
    # tmp_path has no code/project/repo, so fallback
    rep = workflow_engine.run_ecosystem_sweep(smoothing=2.0)  # 2.0 clamped to 1.0 -> 125
    assert rep["smoothing"] == 1.0
    assert rep["scope"] == "xobpm"
    rep2 = workflow_engine.run_ecosystem_sweep(smoothing=-1.0)
    assert rep2["smoothing"] == 0.0
    # path_verified false -> ATTENTION_REQUIRED is covered via fallback


def test_main_check_interaction_and_sweep(monkeypatch, capsys):
    # covers 133-147 main()
    monkeypatch.setattr(sys, "argv", ["prog", "--json", "--check-interaction", "xobpm", "mangrove", "subprocess"])
    with pytest.raises(SystemExit) as e:
        workflow_engine.main()
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "tree_channel_approved" in out

    monkeypatch.setattr(sys, "argv", ["prog", "--json"])
    # need workspace_root to have healthy path; use tmp but will fallback
    with pytest.raises(SystemExit) as e2:
        workflow_engine.main()
    assert e2.value.code in (0, 1)


def test_adapter_outside_workspace(tmp_path):
    # covers adapter.py:30-36 outside workspace check
    p = tmp_path / "script.py"
    p.write_text("print('hi')")
    # make workspace root be different temp so file is outside (mock is_inside to False)
    import xobpm.paths as paths

    orig = paths.is_inside_workspace
    try:
        paths.is_inside_workspace = lambda _: False  # type: ignore[assignment]
        res = run_pipeline_workflow(workflow_script_path=str(p))
        assert res["success"] is False
        assert "outside" in res["error"]
    finally:
        paths.is_inside_workspace = orig  # type: ignore[assignment]


def test_adapter_not_found():
    """An in-workspace path that does not exist reports not-found."""
    from xobpm.paths import workspace_root

    missing = workspace_root() / "notfound_xyz_12345.py"
    res = run_pipeline_workflow(workflow_script_path=str(missing))
    assert res["success"] is False
    assert "not found" in res["error"]


def test_adapter_refuses_outside_path_without_leaking_existence():
    """Boundary is checked before existence, so an outside path never reveals
    whether it exists — both a real and a bogus outside path give the same
    'outside the workspace' answer, not a distinguishable not-found."""
    real_outside = run_pipeline_workflow(workflow_script_path="/etc/hostname")
    bogus_outside = run_pipeline_workflow(workflow_script_path="/etc/nonexistent_xyz_12345")

    for res in (real_outside, bogus_outside):
        assert res["success"] is False
        assert "outside the workspace" in res["error"]
        assert "not found" not in res["error"]


def test_adapter_success_and_makedirs(monkeypatch, tmp_path):
    # covers 47 makedirs and 58 non-zero empty stdout
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    res = run_pipeline_workflow(check_interaction=("xobpm", "mangrove", "subprocess"))
    # success path returns InteractionVerdict when check_interaction given
    assert "allowed" in res or "workflow" in res or "ecosystem_healthy" in res


def test_adapter_subprocess_error(monkeypatch):
    # covers 63-64 exception catch via mocked subprocess.run raising
    import subprocess as sp

    orig = sp.run

    def fake(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(sp, "run", fake)
    res = run_pipeline_workflow()
    assert res["success"] is False
    assert "boom" in res["error"]
    monkeypatch.setattr(sp, "run", orig)
