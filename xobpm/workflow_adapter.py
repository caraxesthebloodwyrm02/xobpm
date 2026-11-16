"""Pipeline workflow integration adapter for xobpm."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any


def default_workflow_script() -> str:
    """Where `run_pipeline_workflow` looks for the pipeline script by default.

    Exposed so callers (and tests deciding whether to skip) share one definition.
    """
    workspace_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../../.."))
    return os.path.join(workspace_root, "scripts/tree_shaped_workflow.py")


def run_pipeline_workflow(
    smoothing: float = 0.75,
    fail_fast: bool = True,
    target_node: str | None = None,
    check_interaction: tuple[str, str, str] | list[str] | None = None,
    workflow_script_path: str | None = None,
) -> dict[str, Any]:
    """
    Executes the workspace baseline pipeline workflow via subprocess isolation.
    Maintains xobpm's zero-import architecture and stdlib-only contract.
    """
    workspace_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../../.."))
    if workflow_script_path is None:
        workflow_script_path = default_workflow_script()

    if not os.path.exists(workflow_script_path):
        return {
            "success": False,
            "error": f"Workflow script not found at {workflow_script_path}",
        }

    cmd = [
        sys.executable,
        workflow_script_path,
        "--json",
        f"--smoothing={smoothing}",
    ]
    if check_interaction:
        cmd.extend(["--check-interaction", *check_interaction])

    cache_dir = os.environ.get("UV_CACHE_DIR") or os.path.join(workspace_root, "scratch", "uvcache")
    env = dict(os.environ)
    env["UV_CACHE_DIR"] = cache_dir
    env.pop("VIRTUAL_ENV", None)
    os.makedirs(cache_dir, exist_ok=True)

    try:
        proc = subprocess.run(  # noqa: S603 - argv is a list; shell is never used
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        if proc.returncode != 0 and not proc.stdout.strip():
            return {
                "success": False,
                "error": proc.stderr.strip() or f"Process exited with code {proc.returncode}",
            }
        return json.loads(proc.stdout)
    except Exception as err:
        return {
            "success": False,
            "error": str(err),
        }
