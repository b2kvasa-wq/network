#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/../config/network.env"

CONN_NAME=$(nmcli -t -f NAME,DEVICE connection show --active | awk -F: -v dev="${WIFI_IFACE}" '$2 == dev {print $1; exit}')
if [[ -z "${CONN_NAME}" ]]; then
  echo "No active NetworkManager connection found on ${WIFI_IFACE}. Connect to Wi-Fi/hotspot first."
  exit 1
fi

GW=$(ip -o -4 route show default dev "${WIFI_IFACE}" | awk '{print $3; exit}')
GW=${GW:-192.168.1.1}

echo "Setting static IP ${CONTROLLER_IP}/24 (gateway ${GW}) on '${CONN_NAME}' (${WIFI_IFACE})..."
nmcli connection modify "${CONN_NAME}" ipv4.method manual ipv4.addresses "${CONTROLLER_IP}/24" ipv4.gateway "${GW}" ipv4.dns "8.8.8.8"
nmcli connection up "${CONN_NAME}"
for _ in $(seq 1 10); do
  if ip -4 -o addr show dev "${WIFI_IFACE}" | grep -q "${CONTROLLER_IP}/"; then
    break
  fi
  sleep 0.5
done
ip -br addr show dev "${WIFI_IFACE}"
