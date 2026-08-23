"""Tests for the portable workflow engine used by cloud checkouts."""

from __future__ import annotations

from xobpm import workflow_engine


def test_standalone_scope_is_healthy(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("SERIES_WORKSPACE_ROOT", raising=False)
    monkeypatch.setattr(workflow_engine, "workspace_root", lambda: tmp_path)
    report = workflow_engine.run_ecosystem_sweep()
    assert report["scope"] == "xobpm"
    assert report["ecosystem_healthy"] is True


def test_cross_package_import_is_refused() -> None:
    verdict = workflow_engine.evaluate_interaction("xobpm", "mangrove", "python_import")
    assert verdict.allowed is False
    assert verdict.rule_id == "tree_no_cross_imports"


def test_declared_subprocess_is_allowed() -> None:
    verdict = workflow_engine.evaluate_interaction("xobpm", "mangrove", "subprocess")
    assert verdict.allowed is True
