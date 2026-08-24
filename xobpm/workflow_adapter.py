"""Pipeline workflow integration adapter for xobpm."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

from .paths import subprocess_env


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
    if workflow_script_path is None:
        cmd = [sys.executable, "-m", "xobpm.workflow_engine"]
    elif not os.path.isfile(workflow_script_path):
        return {"success": False, "error": f"Workflow script not found at {workflow_script_path}"}
    else:
        from pathlib import Path as _Path

        from .paths import is_inside_workspace as _is_inside

        if not _is_inside(_Path(workflow_script_path)):
            return {"success": False, "error": f"Workflow script {workflow_script_path!r} resolves outside the workspace"}
        cmd = [sys.executable, workflow_script_path]
    cmd.extend(["--json", f"--smoothing={smoothing}"])
    if check_interaction:
        cmd.extend(["--check-interaction", *check_interaction])

    # Honour an explicit UV_CACHE_DIR; otherwise leave uv to its own default
    # rather than inventing a path. Writing a cache into the workspace bloats
    # every workspace-wide scan (system/probes walks this tree).
    env = subprocess_env()
    cache_dir = os.environ.get("UV_CACHE_DIR")
    if cache_dir:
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
