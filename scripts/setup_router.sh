#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/../config/network.env"

echo "[1/5] Enabling IPv4 forwarding and disabling ICMP redirects on ${WIFI_IFACE}..."
sudo sysctl -w net.ipv4.ip_forward=1
sudo sysctl -w net.ipv4.conf.all.send_redirects=0
sudo sysctl -w "net.ipv4.conf.${WIFI_IFACE}.send_redirects=0"

echo "[2/5] Allowing transit traffic through Linux FORWARD chain..."
sudo iptables -P FORWARD ACCEPT

echo "[3/5] Creating safe virtual telecom interface (${DUMMY_IFACE})..."
sudo ip link add "${DUMMY_IFACE}" type dummy 2>/dev/null || true
sudo ip link set "${DUMMY_IFACE}" up

echo "[4/5] Ensuring normal MTU 1500 and clearing leftover tc rules..."
sudo tc qdisc del dev "${WIFI_IFACE}" root 2>/dev/null || true
sudo ip link set "${WIFI_IFACE}" mtu 1500

echo "[5/5] Protecting out-of-band management port TCP ${CONTROL_PORT}..."
sudo iptables -C INPUT -p tcp --dport "${CONTROL_PORT}" -j ACCEPT 2>/dev/null || \
  sudo iptables -I INPUT 1 -p tcp --dport "${CONTROL_PORT}" -j ACCEPT
sudo iptables -C OUTPUT -p tcp --sport "${CONTROL_PORT}" -j ACCEPT 2>/dev/null || \
  sudo iptables -I OUTPUT 1 -p tcp --sport "${CONTROL_PORT}" -j ACCEPT

echo "Error Controller PC 2 router pre-flight complete."
