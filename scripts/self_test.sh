#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/../config/network.env"

BASE_URL="http://127.0.0.1:${CONTROL_PORT}"

echo "[1/5] Checking /health..."
curl -fsS "${BASE_URL}/health"
echo ""

echo "[2/5] Injecting CFG-MTU-MISMATCH-010..."
curl -fsS -X POST "${BASE_URL}/inject/CFG-MTU-MISMATCH-010" >/dev/null
ip link show dev "${WIFI_IFACE}" | grep mtu

echo "[3/5] Checking /cli show mtu..."
curl -fsS -X POST "${BASE_URL}/cli" -H "Content-Type: application/json" -d '{"command":"show mtu"}'
echo ""

echo "[4/5] Healing CFG-MTU-MISMATCH-010..."
curl -fsS -X POST "${BASE_URL}/heal/CFG-MTU-MISMATCH-010" >/dev/null
ip link show dev "${WIFI_IFACE}" | grep mtu

echo "[5/5] Checking /cli show faults..."
curl -fsS -X POST "${BASE_URL}/cli" -H "Content-Type: application/json" -d '{"command":"show faults"}'
echo ""
echo "Self-test passed!"
