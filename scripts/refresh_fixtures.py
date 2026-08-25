"""Utility to refresh catalog fixtures from live workspace binaries.

Usage:
    uv run python scripts/refresh_fixtures.py

This script reads the live catalog output from `galvastron` and `mangrove`, validates
their structural integrity against known schemas, and idempotently refreshes
`tests/fixtures/galvastron-control.json` and `tests/fixtures/mangrove-registry.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from xobpm.harvest.galvastron import CONTROL_SCHEMA, read_control_json, validate_payload
from xobpm.harvest.mangrove import read_registry
from xobpm.paths import galvastron_root, mangrove_python, mangrove_root


def refresh_galvastron_fixture(fixtures_dir: Path) -> bool:
    print("Checking galvastron catalog...")
    root = galvastron_root()
    binary = root / "bin" / "galvastron"
    if not binary.exists():
        print(f"  [SKIP] galvastron binary not found at {binary}. Run `make build` there first.")
        return False

    payload = read_control_json(root)
    validate_payload(payload)
    if payload.get("schema_version") != CONTROL_SCHEMA:
        raise ValueError(f"Schema version mismatch: {payload.get('schema_version')} != {CONTROL_SCHEMA}")

    dest = fixtures_dir / "galvastron-control.json"
    formatted = json.dumps(payload, indent=2) + "\n"
    dest.write_text(formatted, encoding="utf-8")
    print(f"  [OK] Successfully refreshed {dest.relative_to(fixtures_dir.parent.parent)}")
    return True


def refresh_mangrove_fixture(fixtures_dir: Path) -> bool:
    print("Checking mangrove registry...")
    root = mangrove_root()
    py = mangrove_python()
    if not py.exists():
        print(f"  [SKIP] mangrove python venv not found at {py}. Run `uv sync --group dev` there first.")
        return False

    entries = read_registry(root, python=py)
    if len(entries) != 13:
        raise ValueError(f"Expected 13 mangrove phases, found {len(entries)}")

    dest = fixtures_dir / "mangrove-registry.json"
    formatted = json.dumps(entries, indent=2) + "\n"
    dest.write_text(formatted, encoding="utf-8")
    print(f"  [OK] Successfully refreshed {dest.relative_to(fixtures_dir.parent.parent)}")
    return True


def main() -> int:
    fixtures_dir = Path(__file__).parent.parent / "tests" / "fixtures"
    if not fixtures_dir.is_dir():
        print(f"Error: Fixtures directory not found at {fixtures_dir}", file=sys.stderr)
        return 1

    print(f"Refreshing fixtures in {fixtures_dir}...")
    galv_ok = refresh_galvastron_fixture(fixtures_dir)
    mang_ok = refresh_mangrove_fixture(fixtures_dir)

    print("\nSummary:")
    print(f"  galvastron-control.json: {'REFRESHED' if galv_ok else 'SKIPPED (binary absent)'}")
    print(f"  mangrove-registry.json:  {'REFRESHED' if mang_ok else 'SKIPPED (venv absent)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
