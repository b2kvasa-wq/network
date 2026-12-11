#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${PROJECT_DIR}"
sudo bash scripts/setup_router.sh
exec sudo .venv/bin/python -m uvicorn src.agent_server:app --host 0.0.0.0 --port 9100
