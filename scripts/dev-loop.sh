#!/usr/bin/env bash
# dev-loop.sh — iterate the L1 loop driver against the working tree.
#
# For each Python file in the unstaged diff, run a targeted check: ruff on the
# file, and pytest on the matching tests/test_<name>.py if it exists. Emits a
# one-line pass/fail per file and exits non-zero if any check is red. Safe to
# run repeatedly — each invocation reads git state fresh.
#
# Usage:
#   bash scripts/dev-loop.sh                # all changed .py in working tree
#   bash scripts/dev-loop.sh --staged       # only staged changes (pre-commit)
#   bash scripts/dev-loop.sh --quiet        # summary line only
#
# Exit: 0 all green | 1 at least one red | 2 bad usage | 3 unmeasured.
#
# Does NOT install or modify the package. Does NOT touch .claude/. Does NOT
# mutate git state. The boundary hook is irrelevant here — every command runs
# in-workspace, and the script is meant to be invoked by an agent or by
# /loop, not auto-triggered.
#
# Conventions matched: scripts/refresh_fixtures.py lives alongside, /loop body
# is "edit → run dev-loop.sh → fix → repeat", upstream gate is
# system/verify-readiness.sh which this complements but does not replace.

set -euo pipefail

cd "$(dirname "$0")/.."

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

# Load dev environment if available
if [ -f ".env" ]; then
    set -a; source ".env"; set +a
elif [ -f ".env.example" ]; then
    set -a; source ".env.example"; set +a
fi

unset VIRTUAL_ENV || true
export UV_CACHE_DIR="${UV_CACHE_DIR:-${TMPDIR:-/tmp}/uv-cache}"

STAGED=0
QUIET=0
while [ $# -gt 0 ]; do
    case "$1" in
        --staged) STAGED=1; shift ;;
        --quiet) QUIET=1; shift ;;
        -h|--help)
            sed -n '2,18p' "$0"
            exit 0
            ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

if [ "$STAGED" -eq 1 ]; then
    CHANGED=$(git diff --cached --name-only -- '*.py' || true)
else
    CHANGED=$(git diff --name-only HEAD -- '*.py' || true)
fi

if [ -z "$CHANGED" ]; then
    [ "$QUIET" -eq 1 ] || echo "dev-loop: no python changes"
    exit 0
fi

RED=0
SUMMARY=()

for f in $CHANGED; do
    [ -f "$f" ] || continue
    base=$(basename "$f" .py)
    test_file="tests/test_${base}.py"

    ruff_ok=1
    if uv run ruff check "$f" >/dev/null 2>&1; then
        ruff_status="clean"
    else
        ruff_status="RED"
        ruff_ok=0
    fi

    pytest_status="(no test file)"
    pytest_ok=1
    if [ -f "$test_file" ]; then
        if out=$(uv run python -m pytest "$test_file" -q --no-header 2>&1 | tail -1); then
            if printf '%s' "$out" | grep -qE "^[0-9]+ passed"; then
                pytest_status="$out"
            else
                pytest_status="RED: $out"
                pytest_ok=0
            fi
        else
            pytest_status="RED (collection failure)"
            pytest_ok=0
        fi
    fi

    if [ "$ruff_ok" -eq 0 ] || [ "$pytest_ok" -eq 0 ]; then
        RED=1
    fi

    SUMMARY+=("[$([ $ruff_ok -eq 1 ] && [ $pytest_ok -eq 1 ] && echo PASS || echo FAIL)] $f  ruff=$ruff_status  pytest=$pytest_status")
done

if [ "$QUIET" -eq 1 ]; then
    if [ "$RED" -eq 0 ]; then
        echo "dev-loop: all green"
    else
        echo "dev-loop: red"
    fi
else
    printf '%s\n' "${SUMMARY[@]}"
fi

exit "$RED"
