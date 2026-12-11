"""Real-Time Protocol-Explorer-Style PyQt6 Desktop App for Laptop 2 (Error Controller)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QCloseEvent, QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "http://127.0.0.1:9100"

FAULTS: tuple[dict[str, Any], ...] = (
    {
        "code": "LINK-DOWN-001",
        "name": "Link Failure",
        "osi_num": 1,
        "osi": "Layer 1/2",
        "cat": "L1-L2",
        "port": "FORWARD",
        "proto": "ICMP / TCP",
        "rule": "iptables -I FORWARD DROP (Brain <-> Edge)",
        "summary": "Drops all transit frames across CoreRouter-B while keeping port 9100 management open.",
        "steps": [
            "1. Inject iptables FORWARD DROP rule",
            "2. Transit packets vanish mid-hop (.20 -> .30)",
            "3. Edge Tower raises EDGE-UPSTREAM-TIMEOUT",
            "4. Brain correlates Hop 1 vs Hop 2 -> LINK-DOWN-001",
            "5. Heal flushes DROP rules (0% loss)",
        ],
    },
    {
        "code": "PKT-DROP-002",
        "name": "Packet Loss (35%)",
        "osi_num": 2,
        "osi": "Layer 2",
        "cat": "L1-L2",
        "port": "Egress Queue",
        "proto": "tc netem",
        "rule": "tc qdisc netem loss 35% (dst EDGE_IP)",
        "summary": "Simulates degraded physical/backhaul queue dropping 35% of frames toward Edge Target.",
        "steps": [
            "1. Attach tc prio + netem loss 35%",
            "2. ~35% frames drop toward 192.168.1.30",
            "3. Edge Tower emits EDGE-PKT-LOSS",
            "4. Brain Hybrid RAG retrieves JUNIPER-L2 manual",
            "5. Heal deletes root tc qdisc",
        ],
    },
    {
        "code": "LAT-HIGH-003",
        "name": "High Latency (450ms)",
        "osi_num": 4,
        "osi": "Layer 3/4",
        "cat": "L3-L4",
        "port": "Transit Q",
        "proto": "tc netem",
        "rule": "tc netem delay 450ms 40ms (dst EDGE_IP)",
        "summary": "Adds 450ms +/- 40ms transport bufferbloat pushing end-to-end RTT above 300ms SLA.",
        "steps": [
            "1. Attach tc netem delay 450ms 40ms",
            "2. Packets stall in transit queue",
            "3. Edge Tower emits EDGE-HIGH-LATENCY",
            "4. Brain flags SLA breach (> 300ms)",
            "5. Heal restores ~2ms RTT",
        ],
    },
    {
        "code": "CONG-Q-004",
        "name": "Congestion (256kbit)",
        "osi_num": 3,
        "osi": "Layer 2/3",
        "cat": "L3-L4",
        "port": "Token Bucket",
        "proto": "tc rate+delay",
        "rule": "tc netem rate 256kbit delay 200ms 80ms loss 10%",
        "summary": "Throttles transit bandwidth to 256kbit with heavy jitter and 10% queue discard.",
        "steps": [
            "1. Cap bandwidth at 256kbit + jitter",
            "2. Queue backpressure stalls edge stream",
            "3. Combined jitter + loss hits Edge",
            "4. Brain M5 Hybrid RRF isolates CONG-Q-004",
            "5. Heal removes token-bucket shaper",
        ],
    },
    {
        "code": "DNS-TIMEOUT-005",
        "name": "DNS Timeout (Port 53)",
        "osi_num": 7,
        "osi": "Layer 7",
        "cat": "L7",
        "port": "UDP/TCP 53",
        "proto": "DNS",
        "rule": "iptables -I FORWARD -p udp/tcp --dport 53 DROP",
        "summary": "Blocks Layer 7 hostname resolution while lower-layer ICMP pings continue passing.",
        "steps": [
            "1. Drop forwarded UDP/TCP port 53",
            "2. IP pings pass; DNS queries time out",
            "3. Brain UDP-53 probe to .30 fails",
            "4. Brain isolates Layer 7 DNS-TIMEOUT-005",
            "5. Heal unblocks port 53 forwarding",
        ],
    },
    {
        "code": "DHCP-EXHAUST-006",
        "name": "DHCP Exhaust (67/68)",
        "osi_num": 7,
        "osi": "Layer 7",
        "cat": "L7",
        "port": "UDP 67:68",
        "proto": "DHCP",
        "rule": "iptables DROP UDP 67:68 + dhcp_pool_free=0",
        "summary": "Depletes simulated subscriber IP lease pool and blocks DHCP lease renewals.",
        "steps": [
            "1. Exhaust lease pool (0 free) & block 67:68",
            "2. Existing static links stay alive",
            "3. Controller telemetry flags dhcp_pool_free=0",
            "4. Brain retrieves NOKIA-L7 DHCP playbook",
            "5. Heal purges stale leases (50 free)",
        ],
    },
    {
        "code": "BGP-ROUTE-FLAP-007",
        "name": "Route Flap (ip_fwd=0)",
        "osi_num": 3,
        "osi": "Layer 3",
        "cat": "L3-L4",
        "port": "IPv4 Table",
        "proto": "sysctl",
        "rule": "sysctl -w net.ipv4.ip_forward=0",
        "summary": "Disables Linux kernel IPv4 transit forwarding so Hop 1 works but Hop 2 fails.",
        "steps": [
            "1. Set net.ipv4.ip_forward = 0",
            "2. Brain reaches .20, cannot reach .30",
            "3. Edge Tower disconnects completely",
            "4. Brain traces Hop 1 vs Hop 2 -> BGP-ROUTE-FLAP-007",
            "5. Heal restores ip_forward = 1",
        ],
    },
    {
        "code": "IF-ADMIN-DOWN-009",
        "name": "Admin Down (telecom0)",
        "osi_num": 1,
        "osi": "Layer 1/2",
        "cat": "L1-L2",
        "port": "TCP 8080",
        "proto": "ip link / TCP",
        "rule": "ip link set telecom0 down + stop TCP 8080",
        "summary": "Brings down virtual telecom interface and stops port 8080 worker (Connection Refused).",
        "steps": [
            "1. Set telecom0 DOWN & stop TCP :8080",
            "2. ICMP ping passes, TCP :8080 refused",
            "3. Brain TCP probe catches port crash",
            "4. Brain retrieves ERICSSON-L12 playbook",
            "5. Heal brings telecom0 UP & starts :8080",
        ],
    },
    {
        "code": "CFG-MTU-MISMATCH-010",
        "name": "MTU Mismatch (900)",
        "osi_num": 2,
        "osi": "Layer 2/3",
        "cat": "L1-L2",
        "port": "Wi-Fi MTU",
        "proto": "Path MTU / DF",
        "rule": "ip link set WIFI_IFACE mtu 900",
        "summary": "Lowers MTU to 900 bytes: small pings pass while 1472B Don't-Fragment packets blackhole.",
        "steps": [
            "1. Lower Wi-Fi MTU from 1500 to 900",
            "2. Small pings pass; 1472B DF packets drop",
            "3. Brain DF-1472 probe detects blackhole",
            "4. Brain cites MAN-CISCO-L23-010 + INC-8818",
            "5. Heal restores MTU 1500 bytes",
        ],
    },
)

FAULT_BY_CODE: dict[str, dict[str, Any]] = {f["code"]: f for f in FAULTS}


def _load_env_ips(env_path: Path) -> tuple[str, str, str]:
    vals: dict[str, str] = {}
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
    return (
        vals.get("BRAIN_IP", "192.168.1.10"),
        vals.get("CONTROLLER_IP", "192.168.1.20"),
        vals.get("EDGE_IP", "192.168.1.30"),
    )


class ControllerApiClient:
    """HTTP client for local agent and peer laptop status checks."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        self._base_url = base_url.rstrip("/")

    @staticmethod
    def get_url_json(url: str, timeout: float = 0.8) -> dict[str, Any]:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def request_json(self, method: str, path: str, timeout: float = 3.0) -> dict[str, Any]:
        req = urllib.request.Request(f"{self._base_url}{path}", method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def health(self) -> dict[str, Any]:
        return self.request_json("GET", "/health", timeout=0.9)

    def toggle_fault(self, code: str, active: bool) -> dict[str, Any]:
        action = "heal" if active else "inject"
        return self.request_json("POST", f"/{action}/{code}", timeout=6.0)

    def reset_all(self) -> dict[str, Any]:
        return self.request_json("POST", "/reset", timeout=5.0)

    def shutdown(self) -> dict[str, Any]:
        return self.request_json("POST", "/shutdown", timeout=3.0)


class TopologyCanvas(QWidget):
    """60 FPS Protocol-Explorer-style isometric & sequence canvas using QPainter."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(290)
        self._phase = 0.0
        self._view_mode = "NETWORK"  # "NETWORK" | "SEQUENCE"
        self._dark = False
        self._brain_ip = "192.168.1.10"
        self._ctrl_ip = "192.168.1.20"
        self._edge_ip = "192.168.1.30"
        self._brain_up = False
        self._ctrl_up = False
        self._edge_up = False
        self._active_faults: set[str] = set()
        self._selected_code: str = "CFG-MTU-MISMATCH-010"

    def set_ips(self, brain: str, ctrl: str, edge: str) -> None:
        self._brain_ip, self._ctrl_ip, self._edge_ip = brain, ctrl, edge

    def set_theme(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        self.update()

    def update_state(
        self,
        brain_up: bool,
        ctrl_up: bool,
        edge_up: bool,
        active_faults: set[str],
        selected_code: str,
    ) -> None:
        self._brain_up = brain_up
        self._ctrl_up = ctrl_up
        self._edge_up = edge_up
        self._active_faults = set(active_faults)
        self._selected_code = selected_code

    def tick(self) -> None:
        speed = 0.012 if not self._active_faults else 0.006
        if "LAT-HIGH-003" in self._active_faults or "CONG-Q-004" in self._active_faults:
            speed = 0.004
        self._phase = (self._phase + speed) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        bg = QColor("#0b1324") if self._dark else QColor("#f8fafc")
        dot_col = QColor("#1e293b") if self._dark else QColor("#cbd5e1")
        line_col = QColor("#38bdf8") if self._dark else QColor("#1e40af")
        text_col = QColor("#e2e8f0") if self._dark else QColor("#0f172a")
        muted_col = QColor("#94a3b8") if self._dark else QColor("#475569")
        card_bg = QColor("#13203b") if self._dark else QColor("#ffffff")

        p.fillRect(0, 0, w, h, bg)

        # Blueprint dot-matrix background
        p.setPen(QPen(dot_col, 1.5))
        for gx in range(18, w, 24):
            for gy in range(18, h, 24):
                p.drawPoint(gx, gy)

        if self._view_mode == "SEQUENCE":
            self._paint_sequence(p, w, h, line_col, text_col, muted_col, card_bg)
        else:
            self._paint_network(p, w, h, line_col, text_col, muted_col, card_bg)

    def _draw_iso_laptop(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, label: str, ip: str, up: bool, text_col: QColor, muted_col: QColor) -> None:
        # Isometric laptop screen + keyboard deck
        p.setPen(QPen(stroke, 2.0))
        p.setBrush(QBrush(fill))
        deck = QPolygonF([
            QPointF(cx - 42, cy + 8),
            QPointF(cx + 8, cy - 14),
            QPointF(cx + 46, cy + 4),
            QPointF(cx - 4, cy + 28),
        ])
        p.drawPolygon(deck)
        screen = QPolygonF([
            QPointF(cx - 38, cy + 5),
            QPointF(cx - 38, cy - 34),
            QPointF(cx + 10, cy - 54),
            QPointF(cx + 10, cy - 15),
        ])
        p.drawPolygon(screen)

        badge_col = QColor("#10b981") if up else QColor("#94a3b8")
        p.setBrush(QBrush(badge_col))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx + 34, cy - 38), 5, 5)

        p.setPen(text_col)
        p.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 75, cy + 32, 150, 18), Qt.AlignmentFlag.AlignCenter, label)
        p.setPen(muted_col)
        p.setFont(QFont("monospace", 8))
        p.drawText(QRectF(cx - 75, cy + 48, 150, 16), Qt.AlignmentFlag.AlignCenter, ip)

    def _draw_iso_router(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, active_faults: set[str], ctrl_up: bool, text_col: QColor, muted_col: QColor) -> None:
        border = QColor("#ef4444") if active_faults else (QColor("#10b981") if ctrl_up else stroke)
        p.setPen(QPen(border, 2.2))
        p.setBrush(QBrush(fill))
        top = QPolygonF([
            QPointF(cx - 44, cy - 6),
            QPointF(cx, cy - 26),
            QPointF(cx + 44, cy - 6),
            QPointF(cx, cy + 14),
        ])
        p.drawPolygon(top)
        body = QPolygonF([
            QPointF(cx - 44, cy - 6),
            QPointF(cx, cy + 14),
            QPointF(cx + 44, cy - 6),
            QPointF(cx + 44, cy + 12),
            QPointF(cx, cy + 32),
            QPointF(cx - 44, cy + 12),
        ])
        p.drawPolygon(body)
        # Antenna
        p.drawLine(QPointF(cx + 10, cy - 18), QPointF(cx + 10, cy - 42))
        p.drawEllipse(QPointF(cx + 10, cy - 45), 3, 3)

        p.setPen(text_col)
        p.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 95, cy + 36, 190, 18), Qt.AlignmentFlag.AlignCenter, "Laptop 2: Error Controller")
        p.setPen(muted_col)
        p.setFont(QFont("monospace", 8))
        p.drawText(QRectF(cx - 95, cy + 52, 190, 16), Qt.AlignmentFlag.AlignCenter, f"{self._ctrl_ip} (CoreRouter-B)")

    def _draw_iso_tower(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, edge_up: bool, text_col: QColor, muted_col: QColor) -> None:
        border = QColor("#10b981") if edge_up else stroke
        p.setPen(QPen(border, 2.0))
        p.setBrush(QBrush(fill))
        # Isometric telecom server/tower rack
        top = QPolygonF([
            QPointF(cx - 28, cy - 34),
            QPointF(cx + 4, cy - 48),
            QPointF(cx + 34, cy - 34),
            QPointF(cx + 2, cy - 20),
        ])
        p.drawPolygon(top)
        front = QPolygonF([
            QPointF(cx - 28, cy - 34),
            QPointF(cx + 2, cy - 20),
            QPointF(cx + 2, cy + 26),
            QPointF(cx - 28, cy + 12),
        ])
        p.drawPolygon(front)
        side = QPolygonF([
            QPointF(cx + 2, cy - 20),
            QPointF(cx + 34, cy - 34),
            QPointF(cx + 34, cy + 12),
            QPointF(cx + 2, cy + 26),
        ])
        p.drawPolygon(side)

        badge_col = QColor("#10b981") if edge_up else QColor("#94a3b8")
        p.setBrush(QBrush(badge_col))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx + 38, cy - 44), 5, 5)

        p.setPen(text_col)
        p.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 80, cy + 32, 160, 18), Qt.AlignmentFlag.AlignCenter, "Laptop 3: Edge Target")
        p.setPen(muted_col)
        p.setFont(QFont("monospace", 8))
        p.drawText(QRectF(cx - 80, cy + 48, 160, 16), Qt.AlignmentFlag.AlignCenter, f"{self._edge_ip} (Tower #402)")

    def _paint_network(self, p: QPainter, w: int, h: int, line_col: QColor, text_col: QColor, muted_col: QColor, card_bg: QColor) -> None:
        y_mid = h * 0.50
        x1, x2, x3 = w * 0.18, w * 0.50, w * 0.82

        blocked_transit = bool(self._active_faults & {"LINK-DOWN-001", "BGP-ROUTE-FLAP-007"})
        degraded = bool(self._active_faults & {"PKT-DROP-002", "LAT-HIGH-003", "CONG-Q-004", "CFG-MTU-MISMATCH-010"})

        hop1_col = QColor("#10b981") if self._ctrl_up else QColor("#94a3b8")
        hop2_col = QColor("#ef4444") if blocked_transit else (QColor("#f59e0b") if degraded else (QColor("#10b981") if self._ctrl_up else QColor("#94a3b8")))

        # Dashed transit links
        pen1 = QPen(hop1_col, 2.5, Qt.PenStyle.DashLine)
        p.setPen(pen1)
        p.drawLine(QPointF(x1 + 48, y_mid), QPointF(x2 - 48, y_mid))

        pen2 = QPen(hop2_col, 2.5, Qt.PenStyle.DashLine)
        p.setPen(pen2)
        p.drawLine(QPointF(x2 + 48, y_mid), QPointF(x3 - 38, y_mid))

        # Out-of-band management port 9100 arc (always green when running)
        oob_col = QColor("#0ea5e9") if self._ctrl_up else QColor("#94a3b8")
        p.setPen(QPen(oob_col, 1.6, Qt.PenStyle.DotLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(x1, y_mid - 98, x2 - x1, 90), 0, 180 * 16)
        p.setFont(QFont("monospace", 8, QFont.Weight.Bold))
        p.drawText(QRectF(x1, y_mid - 114, x2 - x1, 16), Qt.AlignmentFlag.AlignCenter, "Out-of-Band Control :9100 (EXEMPT)")

        # Animated packets on Hop 1
        if self._ctrl_up:
            px1 = (x1 + 48) + self._phase * ((x2 - 48) - (x1 + 48))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#0284c7")))
            p.drawEllipse(QPointF(px1, y_mid), 5.5, 5.5)

        # Animated packets on Hop 2 (react visually to fault!)
        if self._ctrl_up:
            if blocked_transit:
                # Packet hits barrier halfway and turns red
                bx = (x2 + 48) + 0.45 * ((x3 - 38) - (x2 + 48))
                p.setPen(QPen(QColor("#ef4444"), 3))
                p.drawLine(QPointF(bx, y_mid - 14), QPointF(bx, y_mid + 14))
                p.setFont(QFont("monospace", 8, QFont.Weight.Bold))
                p.drawText(QRectF(x2 + 45, y_mid - 34, (x3 - x2) - 80, 16), Qt.AlignmentFlag.AlignCenter, "DROP / NO ROUTE")
            elif "PKT-DROP-002" in self._active_faults and self._phase > 0.55:
                # Show packet dropping off the wire
                dx = (x2 + 48) + 0.55 * ((x3 - 38) - (x2 + 48))
                dy = y_mid + (self._phase - 0.55) * 90
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#ef4444")))
                p.drawEllipse(QPointF(dx, dy), 5.5, 5.5)
            else:
                px2 = (x2 + 48) + self._phase * ((x3 - 38) - (x2 + 48))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#f59e0b") if degraded else QColor("#10b981")))
                p.drawEllipse(QPointF(px2, y_mid), 5.5, 5.5)

        # Hop labels
        p.setPen(muted_col)
        p.setFont(QFont("monospace", 8))
        p.drawText(QRectF(x1 + 45, y_mid + 10, (x2 - x1) - 90, 16), Qt.AlignmentFlag.AlignCenter, "Wi-Fi Transit Hop 1")
        hop2_txt = "MTU 900 Blackhole" if "CFG-MTU-MISMATCH-010" in self._active_faults else (
            "DNS :53 Blocked" if "DNS-TIMEOUT-005" in self._active_faults else (
            "35% Loss Active" if "PKT-DROP-002" in self._active_faults else (
            "+450ms Delay" if "LAT-HIGH-003" in self._active_faults else "Forwarding Hop 2")))
        p.drawText(QRectF(x2 + 45, y_mid + 10, (x3 - x2) - 80, 16), Qt.AlignmentFlag.AlignCenter, hop2_txt)

        # Draw 3 isometric nodes
        self._draw_iso_laptop(p, x1, y_mid, line_col, card_bg, "Laptop 1: Brain NOC", f"{self._brain_ip} (ROG)", self._brain_up, text_col, muted_col)
        self._draw_iso_router(p, x2, y_mid, line_col, card_bg, self._active_faults, self._ctrl_up, text_col, muted_col)
        self._draw_iso_tower(p, x3, y_mid, line_col, card_bg, self._edge_up, text_col, muted_col)

    def _paint_sequence(self, p: QPainter, w: int, h: int, line_col: QColor, text_col: QColor, muted_col: QColor, card_bg: QColor) -> None:
        lanes = [
            (w * 0.20, f"Brain ({self._brain_ip})"),
            (w * 0.50, f"Controller ({self._ctrl_ip})"),
            (w * 0.80, f"Edge ({self._edge_ip})"),
        ]
        for lx, title in lanes:
            p.setPen(QPen(line_col, 1.5))
            p.setBrush(QBrush(card_bg))
            p.drawRoundedRect(QRectF(lx - 78, 16, 156, 28), 6, 6)
            p.setPen(text_col)
            p.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
            p.drawText(QRectF(lx - 78, 16, 156, 28), Qt.AlignmentFlag.AlignCenter, title)
            p.setPen(QPen(muted_col, 1.4, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(lx, 46), QPointF(lx, h - 18))

        fault = FAULT_BY_CODE.get(self._selected_code, FAULTS[0])
        is_active = self._selected_code in self._active_faults
        msgs = [
            (0, 1, f"GET /health (:9100) [OOB OK]", QColor("#0284c7")),
            (0, 2, f"Probe {fault['proto']} -> Edge", QColor("#ef4444") if is_active else QColor("#10b981")),
            (2, 1, "Cascading Fault / Telemetry" if is_active else "200 OK / EDGE-TOWER-402-OK", QColor("#f59e0b") if is_active else QColor("#10b981")),
            (0, 1, f"POST /heal/{fault['code']} (Auto-Solve)", QColor("#8b5cf6")),
        ]
        for idx, (s_i, d_i, label, col) in enumerate(msgs):
            y = 74 + idx * 48
            sx, dx = lanes[s_i][0], lanes[d_i][0]
            p.setPen(QPen(col, 2))
            p.drawLine(QPointF(sx, y), QPointF(dx, y))
            # Moving dot along sequence message
            dot_x = sx + self._phase * (dx - sx)
            p.setBrush(QBrush(col))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(dot_x, y), 4.5, 4.5)
            p.setPen(text_col)
            p.setFont(QFont("monospace", 8, QFont.Weight.Bold))
            p.drawText(QRectF(min(sx, dx), y - 18, abs(dx - sx), 16), Qt.AlignmentFlag.AlignCenter, label)


class ControllerMainWindow(QMainWindow):
    """Protocol-Explorer-inspired real-time Desktop App for Laptop 2 (Error Controller)."""

    log_signal = pyqtSignal(str)
    mesh_signal = pyqtSignal(dict)

    def __init__(self, project_root: Path = PROJECT_ROOT) -> None:
        super().__init__()
        self._root = project_root
        self._brain_ip, self._ctrl_ip, self._edge_ip = _load_env_ips(self._root / "config" / "network.env")
        self._api = ControllerApiClient()
        self._server_proc: subprocess.Popen[str] | None = None
        self._active_faults: set[str] = set()
        self._selected_code: str = "CFG-MTU-MISMATCH-010"
        self._category: str = "ALL"
        self._dark = False
        self._poll_busy = False
        self._packet_seq = 0
        self._packet_rows: deque[tuple[str, str, str, str, str, str]] = deque(maxlen=40)
        self._last_snapshot_sig: tuple[Any, ...] | None = None

        self.setWindowTitle("System 2 — Error Controller PC 2 (NOC Protocol Explorer)")
        self.resize(1240, 790)
        self._build_ui()

        self.log_signal.connect(self._append_log)
        self.mesh_signal.connect(self._apply_mesh_snapshot)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30 FPS smooth packet flow
        self._anim_timer.timeout.connect(self.canvas.tick)
        self._anim_timer.start()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._schedule_refresh)
        self._poll_timer.start()

        self._apply_theme()
        self._rebuild_fault_list()
        self._update_inspector()
        self._schedule_refresh()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 8, 10, 8)
        root_layout.setSpacing(8)

        # --- TOP BAR (Title + OSI Layer 1-7 + Search + Controls + Theme Toggle) ---
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(10, 6, 10, 6)

        title_col = QVBoxLayout()
        self.title_lbl = QLabel("NOC FAULT EXPLORER — SYSTEM 2")
        self.title_lbl.setFont(QFont("Noto Sans", 12, QFont.Weight.Bold))
        self.sub_lbl = QLabel(f"Kubuntu Transit Router ({self._ctrl_ip}) • Real OS Fault Injector")
        self.sub_lbl.setFont(QFont("Noto Sans", 8))
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.sub_lbl)
        top_layout.addLayout(title_col)

        top_layout.addSpacing(14)
        osi_wrap = QVBoxLayout()
        osi_hdr = QLabel("OSI LAYER")
        osi_hdr.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        osi_wrap.addWidget(osi_hdr)
        osi_row = QHBoxLayout()
        self._osi_badges: dict[int, QLabel] = {}
        for layer_num in range(1, 8):
            lbl = QLabel(str(layer_num))
            lbl.setFixedSize(22, 22)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._osi_badges[layer_num] = lbl
            osi_row.addWidget(lbl)
        osi_wrap.addLayout(osi_row)
        top_layout.addLayout(osi_wrap)

        top_layout.addSpacing(10)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter faults (e.g. MTU, DNS, 002)...")
        self.search_box.setMaximumWidth(210)
        self.search_box.textChanged.connect(self._rebuild_fault_list)
        top_layout.addWidget(self.search_box)

        top_layout.addStretch()

        self.start_btn = QPushButton("▶ START")
        self.start_btn.setStyleSheet("background-color:#059669;color:white;border:none;padding:8px 14px;border-radius:6px;font-weight:bold;")
        self.start_btn.clicked.connect(self._on_start_clicked)
        top_layout.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹ STOP && RESTORE")
        self.stop_btn.setStyleSheet("background-color:#dc2626;color:white;border:none;padding:8px 14px;border-radius:6px;font-weight:bold;")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        top_layout.addWidget(self.stop_btn)

        self.reset_btn = QPushButton("↺ RESET ALL")
        self.reset_btn.setStyleSheet("background-color:#d97706;color:white;border:none;padding:8px 12px;border-radius:6px;font-weight:bold;")
        self.reset_btn.clicked.connect(self._on_reset_faults)
        top_layout.addWidget(self.reset_btn)

        self.theme_btn = QPushButton("🌙 Dark")
        self.theme_btn.clicked.connect(self._toggle_theme)
        top_layout.addWidget(self.theme_btn)

        root_layout.addWidget(topbar)

        # --- MAIN 3-COLUMN WORKSPACE ---
        mid_split = QSplitter(Qt.Orientation.Horizontal)

        # LEFT SIDEBAR: Fault Explorer Accordion List
        left_panel = QFrame()
        left_panel.setObjectName("SidePanel")
        left_panel.setMinimumWidth(290)
        left_panel.setMaximumWidth(340)
        left_layout = QVBoxLayout(left_panel)

        cat_row = QHBoxLayout()
        self._cat_buttons: dict[str, QPushButton] = {}
        for cat in ("ALL", "L1-L2", "L3-L4", "L7"):
            b = QPushButton(cat)
            b.clicked.connect(lambda _c=False, k=cat: self._set_category(k))
            self._cat_buttons[cat] = b
            cat_row.addWidget(b)
        left_layout.addLayout(cat_row)

        self.fault_scroll = QScrollArea()
        self.fault_scroll.setWidgetResizable(True)
        self.fault_list_container = QWidget()
        self.fault_list_layout = QVBoxLayout(self.fault_list_container)
        self.fault_list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.fault_scroll.setWidget(self.fault_list_container)
        left_layout.addWidget(self.fault_scroll)
        mid_split.addWidget(left_panel)

        # CENTER + BOTTOM RIGHT AREA
        center_split = QSplitter(Qt.Orientation.Vertical)

        # CENTER TOP: [NETWORK | SEQUENCE] + Isometric Canvas
        center_panel = QFrame()
        center_panel.setObjectName("CenterPanel")
        c_layout = QVBoxLayout(center_panel)
        c_top = QHBoxLayout()
        self.net_view_btn = QPushButton("NETWORK")
        self.seq_view_btn = QPushButton("SEQUENCE")
        self.net_view_btn.clicked.connect(lambda: self._switch_view("NETWORK"))
        self.seq_view_btn.clicked.connect(lambda: self._switch_view("SEQUENCE"))
        c_top.addWidget(self.net_view_btn)
        c_top.addWidget(self.seq_view_btn)
        c_top.addStretch()
        self.status_pill = QLabel("STATUS: STOPPED")
        self.status_pill.setFont(QFont("monospace", 9, QFont.Weight.Bold))
        c_top.addWidget(self.status_pill)
        c_layout.addLayout(c_top)

        self.canvas = TopologyCanvas()
        self.canvas.set_ips(self._brain_ip, self._ctrl_ip, self._edge_ip)
        c_layout.addWidget(self.canvas)
        center_split.addWidget(center_panel)

        # BOTTOM: Live Packet Flow Table + Controller Setup & Activity Terminal (Always Visible!)
        bottom_split = QSplitter(Qt.Orientation.Horizontal)

        pkt_panel = QFrame()
        pkt_panel.setObjectName("BottomPanel")
        pkt_layout = QVBoxLayout(pkt_panel)
        pkt_hdr = QLabel("LIVE PACKET FLOW (3-LAPTOP WIRE TRACE)")
        pkt_hdr.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        pkt_layout.addWidget(pkt_hdr)
        self.pkt_table = QTableWidget(0, 6)
        self.pkt_table.setHorizontalHeaderLabels(["NO.", "TIME", "SOURCE", "DESTINATION", "PROTOCOL", "INFO"])
        self.pkt_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pkt_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.pkt_table.verticalHeader().setVisible(False)
        pkt_layout.addWidget(self.pkt_table)
        bottom_split.addWidget(pkt_panel)

        term_panel = QFrame()
        term_panel.setObjectName("BottomPanel")
        term_layout = QVBoxLayout(term_panel)
        term_hdr = QLabel("CONTROLLER SETUP && ACTIVITY TERMINAL")
        term_hdr.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        term_layout.addWidget(term_hdr)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        term_layout.addWidget(self.log_view)
        bottom_split.addWidget(term_panel)
        bottom_split.setSizes([520, 420])

        center_split.addWidget(bottom_split)
        center_split.setSizes([380, 260])
        mid_split.addWidget(center_split)

        # RIGHT PANEL: Protocol / Fault Overview + Live 3-Laptop & Kernel Specs
        right_panel = QFrame()
        right_panel.setObjectName("SidePanel")
        right_panel.setMinimumWidth(260)
        right_panel.setMaximumWidth(320)
        r_layout = QVBoxLayout(right_panel)

        self.ov_title = QLabel("FAULT OVERVIEW")
        self.ov_title.setFont(QFont("Noto Sans", 10, QFont.Weight.Bold))
        r_layout.addWidget(self.ov_title)

        self.ov_code_lbl = QLabel(self._selected_code)
        self.ov_code_lbl.setFont(QFont("Noto Sans", 12, QFont.Weight.Bold))
        r_layout.addWidget(self.ov_code_lbl)

        self.ov_desc = QLabel("")
        self.ov_desc.setWordWrap(True)
        r_layout.addWidget(self.ov_desc)

        self.ov_specs = QLabel("")
        self.ov_specs.setWordWrap(True)
        self.ov_specs.setFont(QFont("monospace", 8))
        r_layout.addWidget(self.ov_specs)

        self.inject_sel_btn = QPushButton("⚡ INJECT SELECTED FAULT")
        self.inject_sel_btn.clicked.connect(lambda: self._on_toggle_fault(self._selected_code))
        r_layout.addWidget(self.inject_sel_btn)

        r_layout.addSpacing(10)
        mesh_hdr = QLabel("LIVE 3-LAPTOP NODES")
        mesh_hdr.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        r_layout.addWidget(mesh_hdr)

        self.node_mesh_lbl = QLabel("")
        self.node_mesh_lbl.setWordWrap(True)
        self.node_mesh_lbl.setFont(QFont("monospace", 8))
        r_layout.addWidget(self.node_mesh_lbl)

        self.kernel_lbl = QLabel("Kernel: waiting for /health...")
        self.kernel_lbl.setWordWrap(True)
        self.kernel_lbl.setFont(QFont("monospace", 8))
        r_layout.addWidget(self.kernel_lbl)
        r_layout.addStretch()

        mid_split.addWidget(right_panel)
        mid_split.setSizes([300, 660, 280])
        root_layout.addWidget(mid_split)

    def _apply_theme(self) -> None:
        self.canvas.set_theme(self._dark)
        if self._dark:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background-color: #0b1120; color: #e2e8f0; }
                QFrame#TopBar, QFrame#SidePanel, QFrame#CenterPanel, QFrame#BottomPanel {
                    background-color: #111a2e; border: 1px solid #233252; border-radius: 8px;
                }
                QLineEdit { background-color: #090f1d; border: 1px solid #334155; border-radius: 6px; padding: 5px 8px; color: #e2e8f0; }
                QPushButton { background-color: #1e293b; border: 1px solid #334155; border-radius: 6px; padding: 6px 10px; color: #e2e8f0; font-weight: bold; }
                QPushButton:hover { background-color: #334155; }
                QTableWidget { background-color: #090f1d; color: #cbd5e1; gridline-color: #1e293b; font-family: monospace; font-size: 11px; }
                QHeaderView::section { background-color: #13203b; color: #94a3b8; border: 1px solid #233252; padding: 4px; font-weight: bold; }
                QTextEdit { background-color: #070b14; border: 1px solid #1e293b; border-radius: 6px; color: #a7f3d0; font-family: monospace; font-size: 11px; }
                """
            )
            self.theme_btn.setText("☀ Light")
        else:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background-color: #eef2f7; color: #0f172a; }
                QFrame#TopBar, QFrame#SidePanel, QFrame#CenterPanel, QFrame#BottomPanel {
                    background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px;
                }
                QLineEdit { background-color: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; padding: 5px 8px; color: #0f172a; }
                QPushButton { background-color: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 10px; color: #1e293b; font-weight: bold; }
                QPushButton:hover { background-color: #e2e8f0; }
                QTableWidget { background-color: #ffffff; color: #0f172a; gridline-color: #e2e8f0; font-family: monospace; font-size: 11px; }
                QHeaderView::section { background-color: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; padding: 4px; font-weight: bold; }
                QTextEdit { background-color: #0f172a; border: 1px solid #cbd5e1; border-radius: 6px; color: #a7f3d0; font-family: monospace; font-size: 11px; }
                """
            )
            self.theme_btn.setText("🌙 Dark")
        self._update_osi_bar()

    def _toggle_theme(self) -> None:
        self._dark = not self._dark
        self._apply_theme()

    def _switch_view(self, mode: str) -> None:
        self.canvas.set_view_mode(mode)

    def _set_category(self, cat: str) -> None:
        self._category = cat
        self._rebuild_fault_list()

    def _rebuild_fault_list(self) -> None:
        while self.fault_list_layout.count():
            item = self.fault_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        query = self.search_box.text().strip().lower()
        for fault in FAULTS:
            if self._category != "ALL" and fault["cat"] != self._category:
                continue
            if query and query not in f"{fault['code']} {fault['name']} {fault['osi']}".lower():
                continue

            code = fault["code"]
            is_selected = code == self._selected_code
            is_active = code in self._active_faults

            card = QFrame()
            border = "#ef4444" if is_active else ("#1d4ed8" if is_selected else "#cbd5e1")
            bg = "#fee2e2" if (is_active and not self._dark) else (
                "#450a0a" if (is_active and self._dark) else (
                "#eff6ff" if (is_selected and not self._dark) else (
                "#172554" if (is_selected and self._dark) else "transparent")))
            card.setStyleSheet(f"QFrame {{ border: 1px solid {border}; border-radius: 6px; background-color: {bg}; padding: 4px; }}")
            cl = QVBoxLayout(card)
            cl.setSpacing(3)

            row_btn = QPushButton(f"{'● ' if is_active else '○ '}{fault['name']} ({fault['osi']})")
            row_btn.setStyleSheet("text-align:left;border:none;background:transparent;font-weight:bold;")
            row_btn.clicked.connect(lambda _c=False, fc=code: self._select_fault(fc))
            cl.addWidget(row_btn)

            if is_selected:
                for step in fault["steps"]:
                    sl = QLabel(step)
                    sl.setWordWrap(True)
                    sl.setFont(QFont("Noto Sans", 8))
                    cl.addWidget(sl)
                act_btn = QPushButton("Heal Fault" if is_active else "Inject Fault")
                act_btn.setStyleSheet(
                    f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:5px;border-radius:5px;"
                )
                act_btn.clicked.connect(lambda _c=False, fc=code: self._on_toggle_fault(fc))
                cl.addWidget(act_btn)

            self.fault_list_layout.addWidget(card)

    def _select_fault(self, code: str) -> None:
        self._selected_code = code
        self._rebuild_fault_list()
        self._update_inspector()

    def _update_osi_bar(self) -> None:
        target_code = next(iter(self._active_faults), self._selected_code)
        osi_num = FAULT_BY_CODE.get(target_code, FAULTS[0])["osi_num"]
        is_fault = bool(self._active_faults)
        for n, lbl in self._osi_badges.items():
            if n == osi_num:
                col = "#dc2626" if is_fault else "#1d4ed8"
                lbl.setStyleSheet(f"background-color:{col};color:white;border-radius:4px;font-weight:bold;")
            else:
                bg = "#1e293b" if self._dark else "#e2e8f0"
                fg = "#94a3b8" if self._dark else "#475569"
                lbl.setStyleSheet(f"background-color:{bg};color:{fg};border-radius:4px;font-weight:bold;")

    def _update_inspector(self) -> None:
        fault = FAULT_BY_CODE.get(self._selected_code, FAULTS[0])
        is_active = self._selected_code in self._active_faults
        self.ov_code_lbl.setText(f"{fault['code']} — {fault['name']}")
        self.ov_desc.setText(fault["summary"])
        self.ov_specs.setText(
            f"OSI LAYER : {fault['osi']}\n"
            f"PROTOCOL  : {fault['proto']}\n"
            f"TARGET    : {fault['port']}\n"
            f"OS RULE   : {fault['rule']}"
        )
        self.inject_sel_btn.setText(f"{'✓ HEAL' if is_active else '⚡ INJECT'} {fault['code']}")
        self.inject_sel_btn.setStyleSheet(
            f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:8px;border-radius:6px;font-weight:bold;"
        )
        self._update_osi_bar()

    def _append_log(self, text: str) -> None:
        self.log_view.append(text)

    def _push_packet_row(self, src: str, dst: str, proto: str, info: str) -> None:
        self._packet_seq += 1
        t = datetime.now().strftime("%H:%M:%S")
        self._packet_rows.appendleft((str(self._packet_seq), t, src, dst, proto, info))
        self.pkt_table.setRowCount(len(self._packet_rows))
        for r_idx, row in enumerate(self._packet_rows):
            for c_idx, val in enumerate(row):
                self.pkt_table.setItem(r_idx, c_idx, QTableWidgetItem(val))

    def _run_async(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _on_start_clicked(self) -> None:
        self.start_btn.setEnabled(False)
        self.log_signal.emit(f"[START] Setting static IP {self._ctrl_ip} and starting Error Controller...")

        def worker() -> None:
            try:
                ip_proc = subprocess.run(
                    ["bash", str(self._root / "scripts" / "set_static_ip.sh")],
                    cwd=str(self._root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if ip_proc.stdout.strip():
                    self.log_signal.emit(ip_proc.stdout.strip())
                if ip_proc.returncode != 0:
                    self.log_signal.emit(f"[WARN] Static IP step returned {ip_proc.returncode}: {ip_proc.stderr.strip()}")

                try:
                    self._api.health()
                    self.log_signal.emit("[INFO] Controller server already running on :9100.")
                    return
                except Exception:
                    pass

                self.log_signal.emit("[AUTH] Requesting administrator permission (KDE password prompt)...")
                self._server_proc = subprocess.Popen(
                    ["pkexec", "bash", str(self._root / "scripts" / "start_controller_root.sh")],
                    cwd=str(self._root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                assert self._server_proc.stdout is not None
                for line in self._server_proc.stdout:
                    clean = line.rstrip()
                    if clean:
                        self.log_signal.emit(clean)
            except Exception as exc:
                self.log_signal.emit(f"[ERROR] Failed to start controller: {exc}")
            finally:
                self.start_btn.setEnabled(True)

        self._run_async(worker)

    def _on_stop_clicked(self) -> None:
        self.log_signal.emit("[STOP] Resetting all faults, stopping server, and restoring Wi-Fi DHCP...")

        def worker() -> None:
            try:
                self._api.shutdown()
                self.log_signal.emit("[OK] Server shut down cleanly and faults cleared.")
            except Exception as exc:
                self.log_signal.emit(f"[INFO] Local shutdown call skipped/ended: {exc}")

            dhcp_proc = subprocess.run(
                ["bash", str(self._root / "scripts" / "restore_dhcp.sh")],
                cwd=str(self._root),
                capture_output=True,
                text=True,
                check=False,
            )
            if dhcp_proc.stdout.strip():
                self.log_signal.emit(dhcp_proc.stdout.strip())
            if dhcp_proc.returncode != 0 and dhcp_proc.stderr.strip():
                self.log_signal.emit(f"[WARN] DHCP restore: {dhcp_proc.stderr.strip()}")

        self._run_async(worker)

    def _on_reset_faults(self) -> None:
        def worker() -> None:
            try:
                self._api.reset_all()
                self.log_signal.emit("[OK] All active faults cleared.")
            except Exception as exc:
                self.log_signal.emit(f"[ERROR] Reset failed (is controller started?): {exc}")

        self._run_async(worker)

    def _on_toggle_fault(self, code: str) -> None:
        is_active = code in self._active_faults
        action = "HEAL" if is_active else "INJECT"

        def worker() -> None:
            try:
                self._api.toggle_fault(code, is_active)
                self.log_signal.emit(f"[OK] {action} -> {code}")
            except Exception as exc:
                self.log_signal.emit(f"[ERROR] {action} {code} failed: {exc}")

        self._run_async(worker)

    def _schedule_refresh(self) -> None:
        if self._poll_busy:
            return
        self._poll_busy = True

        def worker() -> None:
            snap: dict[str, Any] = {"ctrl": None, "brain_up": False, "edge": None}
            try:
                snap["ctrl"] = self._api.health()
            except Exception:
                snap["ctrl"] = None
            try:
                self._api.get_url_json(f"http://{self._brain_ip}:8000/api/state", timeout=0.6)
                snap["brain_up"] = True
            except Exception:
                snap["brain_up"] = False
            try:
                snap["edge"] = self._api.get_url_json(f"http://{self._edge_ip}:9100/health", timeout=0.6)
            except Exception:
                snap["edge"] = None
            self.mesh_signal.emit(snap)

        self._run_async(worker)

    def _apply_mesh_snapshot(self, snap: dict[str, Any]) -> None:
        self._poll_busy = False
        data = snap.get("ctrl")
        brain_up = bool(snap.get("brain_up"))
        edge = snap.get("edge")
        ctrl_up = data is not None

        prev_faults = set(self._active_faults)
        active = set((data or {}).get("active_faults") or [])
        self._active_faults = active

        self.canvas.update_state(brain_up, ctrl_up, edge is not None, active, self._selected_code)

        if active != prev_faults:
            for added in sorted(active - prev_faults):
                self._push_packet_row(self._ctrl_ip, self._edge_ip, "FAULT", f"Injected {added}")
            for cleared in sorted(prev_faults - active):
                self._push_packet_row(self._ctrl_ip, self._edge_ip, "HEAL", f"Cleared {cleared}")
            self._rebuild_fault_list()
            self._update_inspector()

        sig = (ctrl_up, brain_up, edge.get("edge_alarm") if edge else None, tuple(sorted(active)))
        if sig != self._last_snapshot_sig:
            self._last_snapshot_sig = sig
            if ctrl_up:
                self._push_packet_row(self._brain_ip, self._ctrl_ip, "HTTP :9100", "GET /health -> 200 OK")
            if edge:
                self._push_packet_row(self._edge_ip, self._brain_ip, "EDGE", f"Alarm={edge.get('edge_alarm')} RTT={edge.get('upstream_rtt_ms')}")

        if not ctrl_up:
            self.status_pill.setText("STATUS: STOPPED")
            self.status_pill.setStyleSheet("color:#dc2626;")
        elif active:
            self.status_pill.setText(f"OUTAGE: {', '.join(sorted(active))}")
            self.status_pill.setStyleSheet("color:#dc2626;")
        else:
            self.status_pill.setText(f"HEALTHY ({self._ctrl_ip}:9100)")
            self.status_pill.setStyleSheet("color:#059669;")

        edge_txt = f"UP ({edge.get('edge_alarm')})" if edge else "WAITING"
        self.node_mesh_lbl.setText(
            f"Brain ({self._brain_ip}): {'CONNECTED' if brain_up else 'WAITING'}\n"
            f"Ctrl  ({self._ctrl_ip}): {'RUNNING' if ctrl_up else 'STOPPED'}\n"
            f"Edge  ({self._edge_ip}): {edge_txt}"
        )

        if data:
            self.kernel_lbl.setText(
                f"ip_forward : {data.get('ip_forward')}\n"
                f"Wi-Fi MTU  : {data.get('wifi_mtu')}\n"
                f"telecom0   : {data.get('dummy_state')}\n"
                f"Port 8080  : {'UP' if data.get('telecom_port_up') else 'DOWN'}\n"
                f"DHCP Free  : {data.get('dhcp_pool_free')}"
            )
        else:
            self.kernel_lbl.setText("Kernel: agent stopped")

    def closeEvent(self, event: QCloseEvent) -> None:
        try:
            self._api.shutdown()
        except Exception:
            pass
        event.accept()


ErrorControllerWindow = ControllerMainWindow


def main() -> int:
    app = QApplication(sys.argv)
    win = ControllerMainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
