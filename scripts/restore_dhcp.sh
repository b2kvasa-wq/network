#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/../config/network.env"

CONN_NAME=$(nmcli -t -f NAME,DEVICE connection show --active | awk -F: -v dev="${WIFI_IFACE}" '$2 == dev {print $1; exit}')
if [[ -z "${CONN_NAME}" ]]; then
  echo "No active NetworkManager connection found on ${WIFI_IFACE}."
  exit 1
fi

echo "Restoring automatic DHCP on '${CONN_NAME}' (${WIFI_IFACE})..."
nmcli connection modify "${CONN_NAME}" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns ""
nmcli connection up "${CONN_NAME}"
ip -br addr show dev "${WIFI_IFACE}"
