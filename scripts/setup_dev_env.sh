#!/usr/bin/env bash
# setup_dev_env.sh — Prepare and load the xobpm development environment.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

# Load .env if present, otherwise fall back to .env.example values
if [ -f ".env" ]; then
    echo "[xobpm] Loading environment from .env..."
    set -a
    source ".env"
    set +a
elif [ -f ".env.example" ]; then
    echo "[xobpm] Loading environment defaults from .env.example..."
    set -a
    source ".env.example"
    set +a
fi

export UV_CACHE_DIR="${UV_CACHE_DIR:-${TMPDIR:-/tmp}/uv-cache}"
mkdir -p "$UV_CACHE_DIR"

# Unset virtual environment inheritance to ensure uv sync isolation
unset VIRTUAL_ENV || true

echo "[xobpm] Dev environment scope initialized:"
echo "  UV_CACHE_DIR=${UV_CACHE_DIR}"
echo "  XOBPM_HOST=${XOBPM_HOST:-127.0.0.1}"
echo "  XOBPM_PORT=${XOBPM_PORT:-8080}"
echo "  XOBPM_NOISE_THRESHOLD=${XOBPM_NOISE_THRESHOLD:-0.75}"
echo "  XOBPM_MAX_DEPTH=${XOBPM_MAX_DEPTH:-5}"
