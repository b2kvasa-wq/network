#!/usr/bin/env bash
set -u
source "$(dirname "$0")/../config/network.env"

echo "Resetting all temporary faults on ${WIFI_IFACE} and ${DUMMY_IFACE}..."
sudo tc qdisc del dev "${WIFI_IFACE}" root 2>/dev/null || true
sudo iptables -F FORWARD
sudo iptables -P FORWARD ACCEPT
sudo iptables -D INPUT -p tcp --dport "${TELECOM_PORT}" -j DROP 2>/dev/null || true
sudo ip link set "${WIFI_IFACE}" mtu 1500
sudo ip link set "${DUMMY_IFACE}" up 2>/dev/null || true
sudo sysctl -w net.ipv4.ip_forward=1 >/dev/null
echo "All network rules restored to healthy defaults."
