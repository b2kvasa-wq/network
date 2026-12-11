"""Real-Time Protocol-Explorer PyQt6 Desktop App for Laptop 2 (Error Controller)."""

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
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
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
            "2. Transit packets vanish (.20 -> .30)",
            "3. Edge Tower raises EDGE-UPSTREAM-TIMEOUT",
            "4. Brain correlates Hop 1 vs Hop 2",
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
        "summary": "Degrades backhaul queue by dropping 35% of frames toward Edge Target.",
        "steps": [
            "1. Attach tc prio + netem loss 35%",
            "2. ~35% frames drop toward 192.168.1.30",
            "3. Edge Tower emits EDGE-PKT-LOSS",
            "4. Brain RAG retrieves Juniper L2 guide",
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
        "summary": "Adds 450ms +/- 40ms transport bufferbloat pushing RTT above 300ms SLA.",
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
            "4. Brain Hybrid RRF isolates CONG-Q-004",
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
        "summary": "Blocks Layer 7 hostname resolution while lower-layer ICMP pings keep passing.",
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
        "summary": "Depletes subscriber IP lease pool and blocks DHCP lease renewals.",
        "steps": [
            "1. Exhaust lease pool (0 free) & block 67:68",
            "2. Existing static links stay alive",
            "3. Controller telemetry flags pool=0",
            "4. Brain retrieves Nokia L7 playbook",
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
        "summary": "Disables kernel IPv4 transit forwarding so Hop 1 works while Hop 2 fails.",
        "steps": [
            "1. Set net.ipv4.ip_forward = 0",
            "2. Brain reaches .20, cannot reach .30",
            "3. Edge Tower disconnects completely",
            "4. Brain traces Hop 1 vs Hop 2",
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
        "summary": "Brings down virtual interface telecom0 and stops port 8080 worker.",
        "steps": [
            "1. Set telecom0 DOWN & stop TCP :8080",
            "2. ICMP ping passes, TCP :8080 refused",
            "3. Brain TCP probe catches port crash",
            "4. Brain retrieves Ericsson playbook",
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
        "summary": "Lowers MTU to 900 bytes: small pings pass while 1472B DF packets blackhole.",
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
    """Protocol-Explorer isometric & sequence canvas with marching dashed flow."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(250)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._phase = 0.0
        self._dash_offset = 0.0
        self._playing = True
        self._speed = 1.0
        self._view_mode = "NETWORK"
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

    def set_playback(self, playing: bool, speed: float | None = None) -> None:
        self._playing = playing
        if speed is not None:
            self._speed = speed
        self.update()

    def step_once(self) -> None:
        self._phase = (self._phase + 0.14) % 1.0
        self._dash_offset = (self._dash_offset - 3.0) % 24.0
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
        if not self._playing:
            return
        base_speed = 0.014 * self._speed
        if "LAT-HIGH-003" in self._active_faults or "CONG-Q-004" in self._active_faults:
            base_speed *= 0.35
        self._phase = (self._phase + base_speed) % 1.0
        self._dash_offset = (self._dash_offset - 1.1 * self._speed) % 24.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        bg = QColor("#0b1324") if self._dark else QColor("#f8fafc")
        dot_col = QColor("#1e293b") if self._dark else QColor("#cbd5e1")
        line_col = QColor("#38bdf8") if self._dark else QColor("#1e3a8a")
        text_col = QColor("#e2e8f0") if self._dark else QColor("#0f172a")
        muted_col = QColor("#94a3b8") if self._dark else QColor("#475569")
        card_bg = QColor("#13203b") if self._dark else QColor("#ffffff")

        p.fillRect(0, 0, w, h, bg)

        # Blueprint dot-matrix background
        p.setPen(QPen(dot_col, 1.4))
        for gx in range(16, w, 22):
            for gy in range(16, h, 22):
                p.drawPoint(gx, gy)

        if self._view_mode == "SEQUENCE":
            self._paint_sequence(p, w, h, line_col, text_col, muted_col, card_bg)
        else:
            self._paint_network(p, w, h, line_col, text_col, muted_col, card_bg)

    def _draw_dashed_box(self, p: QPainter, rect: QRectF, border_col: QColor, title: str, err_txt: str | None, text_col: QColor, muted_col: QColor) -> None:
        pen = QPen(border_col, 1.4, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([5, 4])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 8, 8)

        p.setPen(text_col)
        p.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
        p.drawText(QRectF(rect.x(), rect.bottom() - 32, rect.width(), 15), Qt.AlignmentFlag.AlignCenter, title)
        p.setPen(QColor("#dc2626") if err_txt else muted_col)
        p.setFont(QFont("monospace", 7, QFont.Weight.Bold if err_txt else QFont.Weight.Normal))
        p.drawText(QRectF(rect.x(), rect.bottom() - 17, rect.width(), 14), Qt.AlignmentFlag.AlignCenter, err_txt or "HEALTHY")

    def _draw_marching_link(self, p: QPainter, p1: QPointF, p2: QPointF, col: QColor, active: bool, packet_col: QColor | None = None, drop_mid: bool = False) -> None:
        pen = QPen(col, 2.2, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([6, 5])
        if active:
            pen.setDashOffset(self._dash_offset)
        p.setPen(pen)
        p.drawLine(p1, p2)

        if active and packet_col is not None:
            if drop_mid and self._phase > 0.50:
                dx = p1.x() + 0.50 * (p2.x() - p1.x())
                dy = p1.y() + 0.50 * (p2.y() - p1.y()) + (self._phase - 0.50) * 55
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#ef4444")))
                p.drawEllipse(QPointF(dx, dy), 5, 5)
            else:
                px = p1.x() + self._phase * (p2.x() - p1.x())
                py = p1.y() + self._phase * (p2.y() - p1.y())
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(packet_col))
                p.drawEllipse(QPointF(px, py), 5, 5)

    def _draw_iso_laptop(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, up: bool) -> None:
        p.setPen(QPen(stroke, 1.8))
        p.setBrush(QBrush(fill))
        p.drawPolygon(QPolygonF([QPointF(cx - 32, cy + 6), QPointF(cx + 6, cy - 10), QPointF(cx + 34, cy + 4), QPointF(cx - 4, cy + 20)]))
        p.drawPolygon(QPolygonF([QPointF(cx - 28, cy + 4), QPointF(cx - 28, cy - 26), QPointF(cx + 8, cy - 42), QPointF(cx + 8, cy - 12)]))
        p.setBrush(QBrush(QColor("#10b981") if up else QColor("#94a3b8")))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx + 26, cy - 30), 4.5, 4.5)

    def _draw_iso_router(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor) -> None:
        p.setPen(QPen(stroke, 2.0))
        p.setBrush(QBrush(fill))
        p.drawPolygon(QPolygonF([QPointF(cx - 34, cy - 4), QPointF(cx, cy - 20), QPointF(cx + 34, cy - 4), QPointF(cx, cy + 12)]))
        p.drawPolygon(QPolygonF([QPointF(cx - 34, cy - 4), QPointF(cx, cy + 12), QPointF(cx + 34, cy - 4), QPointF(cx + 34, cy + 10), QPointF(cx, cy + 26), QPointF(cx - 34, cy + 10)]))
        p.drawLine(QPointF(cx + 8, cy - 14), QPointF(cx + 8, cy - 34))
        p.drawEllipse(QPointF(cx + 8, cy - 36), 3, 3)

    def _draw_iso_server(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, up: bool) -> None:
        p.setPen(QPen(stroke, 1.8))
        p.setBrush(QBrush(fill))
        p.drawPolygon(QPolygonF([QPointF(cx - 20, cy - 22), QPointF(cx + 4, cy - 32), QPointF(cx + 24, cy - 22), QPointF(cx, cy - 12)]))
        p.drawPolygon(QPolygonF([QPointF(cx - 20, cy - 22), QPointF(cx, cy - 12), QPointF(cx, cy + 18), QPointF(cx - 20, cy + 8)]))
        p.drawPolygon(QPolygonF([QPointF(cx, cy - 12), QPointF(cx + 24, cy - 22), QPointF(cx + 24, cy + 8), QPointF(cx, cy + 18)]))
        p.setBrush(QBrush(QColor("#10b981") if up else QColor("#94a3b8")))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx + 28, cy - 28), 4.5, 4.5)

    def _paint_network(self, p: QPainter, w: int, h: int, line_col: QColor, text_col: QColor, muted_col: QColor, card_bg: QColor) -> None:
        # Isometric diagonal layout inspired by Protocol Explorer
        c1 = QPointF(w * 0.16, h * 0.62)  # Laptop 1 Brain (bottom-left)
        c2 = QPointF(w * 0.48, h * 0.48)  # Laptop 2 Controller Router (center)
        c3 = QPointF(w * 0.81, h * 0.62)  # Laptop 3 Edge Target Tower (right)
        c_dns = QPointF(w * 0.68, h * 0.22)  # DNS :53 / DHCP :67-68
        c_svc = QPointF(w * 0.86, h * 0.24)  # Telecom :8080 / telecom0

        blocked = bool(self._active_faults & {"LINK-DOWN-001", "BGP-ROUTE-FLAP-007"})
        pkt_drop = "PKT-DROP-002" in self._active_faults
        degraded = bool(self._active_faults & {"PKT-DROP-002", "LAT-HIGH-003", "CONG-Q-004", "CFG-MTU-MISMATCH-010"})
        dns_err = bool(self._active_faults & {"DNS-TIMEOUT-005", "DHCP-EXHAUST-006"})
        svc_err = "IF-ADMIN-DOWN-009" in self._active_faults

        flow_active = True  # Always show live marching blueprint flow; speed/color reflects real state
        hop1_col = QColor("#059669") if self._ctrl_up else QColor("#3b82f6")
        hop2_col = QColor("#dc2626") if blocked else (QColor("#d97706") if degraded else (QColor("#059669") if self._ctrl_up else QColor("#3b82f6")))
        dns_col = QColor("#dc2626") if dns_err else QColor("#0284c7")
        svc_col = QColor("#dc2626") if svc_err else QColor("#059669")

        # Marching dashed links
        self._draw_marching_link(p, QPointF(c1.x() + 45, c1.y() - 10), QPointF(c2.x() - 45, c2.y() + 2), hop1_col, flow_active, QColor("#1d4ed8"))
        self._draw_marching_link(p, QPointF(c2.x() + 45, c2.y() + 4), QPointF(c3.x() - 36, c3.y() - 8), hop2_col, not blocked, QColor("#d97706") if degraded else QColor("#059669"), drop_mid=pkt_drop)
        self._draw_marching_link(p, QPointF(c2.x() + 22, c2.y() - 20), QPointF(c_dns.x() - 24, c_dns.y() + 10), dns_col, not dns_err, QColor("#0284c7"))
        self._draw_marching_link(p, QPointF(c2.x() + 36, c2.y() - 12), QPointF(c_svc.x() - 24, c_svc.y() + 10), svc_col, not svc_err, QColor("#059669"))

        if blocked:
            bx, by = (c2.x() + c3.x()) * 0.5, (c2.y() + c3.y()) * 0.5
            p.setPen(QPen(QColor("#dc2626"), 3))
            p.drawLine(QPointF(bx - 8, by - 14), QPointF(bx + 8, by + 14))
            p.drawLine(QPointF(bx + 8, by - 14), QPointF(bx - 8, by + 14))

        # Dashed "- - - - -" container boxes with Original Name + Error Name
        active_str = ", ".join(sorted(self._active_faults)) if self._active_faults else None
        self._draw_dashed_box(p, QRectF(c1.x() - 74, c1.y() - 52, 148, 108), hop1_col, f"Brain ({self._brain_ip})", "CONNECTED" if self._brain_up else "STANDBY", text_col, muted_col)
        ctrl_err = f"ERR: {active_str}" if active_str else ("RUNNING" if self._ctrl_up else "STOPPED")
        self._draw_dashed_box(p, QRectF(c2.x() - 88, c2.y() - 48, 176, 104), QColor("#dc2626") if active_str else hop1_col, f"Controller ({self._ctrl_ip})", ctrl_err if active_str else None, text_col, muted_col)
        edge_err = f"CASCADE: {active_str}" if active_str else None
        self._draw_dashed_box(p, QRectF(c3.x() - 74, c3.y() - 50, 148, 106), hop2_col, f"Edge Tower ({self._edge_ip})", edge_err, text_col, muted_col)

        # Draw isometric icons inside containers
        self._draw_iso_laptop(p, c1.x(), c1.y() - 8, line_col, card_bg, self._brain_up)
        self._draw_iso_router(p, c2.x(), c2.y() - 8, QColor("#dc2626") if active_str else line_col, card_bg)
        self._draw_iso_server(p, c3.x(), c3.y() - 10, line_col, card_bg, self._edge_up)

        # Sub-nodes (DNS/DHCP + Telecom :8080)
        self._draw_iso_server(p, c_dns.x(), c_dns.y(), dns_col, card_bg, not dns_err)
        p.setPen(QColor("#dc2626") if dns_err else text_col)
        p.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        p.drawText(QRectF(c_dns.x() - 70, c_dns.y() + 20, 140, 14), Qt.AlignmentFlag.AlignCenter, "ERR: DNS/DHCP BLOCK" if dns_err else "DNS :53 / DHCP :67")

        self._draw_iso_server(p, c_svc.x(), c_svc.y(), svc_col, card_bg, not svc_err)
        p.setPen(QColor("#dc2626") if svc_err else text_col)
        p.drawText(QRectF(c_svc.x() - 70, c_svc.y() + 20, 140, 14), Qt.AlignmentFlag.AlignCenter, "ERR: IF-ADMIN-DOWN" if svc_err else "Telecom :8080 / telecom0")

    def _paint_sequence(self, p: QPainter, w: int, h: int, line_col: QColor, text_col: QColor, muted_col: QColor, card_bg: QColor) -> None:
        lanes = [
            (w * 0.20, f"Brain ({self._brain_ip})"),
            (w * 0.50, f"Controller ({self._ctrl_ip})"),
            (w * 0.80, f"Edge ({self._edge_ip})"),
        ]
        for lx, title in lanes:
            p.setPen(QPen(line_col, 1.5))
            p.setBrush(QBrush(card_bg))
            p.drawRoundedRect(QRectF(lx - 76, 12, 152, 26), 5, 5)
            p.setPen(text_col)
            p.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
            p.drawText(QRectF(lx - 76, 12, 152, 26), Qt.AlignmentFlag.AlignCenter, title)
            pen = QPen(muted_col, 1.3, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([5, 4])
            p.setPen(pen)
            p.drawLine(QPointF(lx, 40), QPointF(lx, h - 14))

        fault = FAULT_BY_CODE.get(self._selected_code, FAULTS[0])
        is_active = self._selected_code in self._active_faults
        msgs = [
            (0, 1, "GET /health (:9100) [OOB Exempt]", QColor("#0284c7")),
            (0, 2, f"Probe {fault['proto']} -> Edge", QColor("#dc2626") if is_active else QColor("#059669")),
            (2, 1, f"ERR: {fault['code']}" if is_active else "200 OK / EDGE-TOWER-402-OK", QColor("#d97706") if is_active else QColor("#059669")),
            (0, 1, f"POST /heal/{fault['code']}", QColor("#7c3aed")),
        ]
        for idx, (s_i, d_i, label, col) in enumerate(msgs):
            y = 66 + idx * 42
            sx, dx = lanes[s_i][0], lanes[d_i][0]
            self._draw_marching_link(p, QPointF(sx, y), QPointF(dx, y), col, True, col)
            p.setPen(text_col)
            p.setFont(QFont("monospace", 8, QFont.Weight.Bold))
            p.drawText(QRectF(min(sx, dx), y - 16, abs(dx - sx), 14), Qt.AlignmentFlag.AlignCenter, label)


class ControllerMainWindow(QMainWindow):
    """Compact, responsive Protocol-Explorer Desktop App for Laptop 2."""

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
        self._playing = True
        self._poll_busy = False
        self._packet_seq = 0
        self._packet_rows: deque[tuple[str, str, str, str, str, str]] = deque(maxlen=40)
        self._last_snapshot_sig: tuple[Any, ...] | None = None

        self.setWindowTitle("System 2 — Error Controller PC 2 (NOC Protocol Explorer)")
        self.resize(1220, 760)
        self.setMinimumSize(920, 620)
        self._build_ui()

        self.log_signal.connect(self._append_log)
        self.mesh_signal.connect(self._apply_mesh_snapshot)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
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
        root_layout.setContentsMargins(8, 6, 8, 6)
        root_layout.setSpacing(6)

        # TOP BAR
        topbar = QFrame()
        topbar.setObjectName("CardFrame")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(10, 6, 10, 6)
        top_layout.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.title_lbl = QLabel("NOC FAULT EXPLORER — SYSTEM 2")
        self.title_lbl.setFont(QFont("Noto Sans", 11, QFont.Weight.Bold))
        self.sub_lbl = QLabel(f"Error Controller ({self._ctrl_ip}) • Real OS Fault Injector")
        self.sub_lbl.setFont(QFont("Noto Sans", 8))
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.sub_lbl)
        top_layout.addLayout(title_col)

        # Clickable OSI Layer 1-7 buttons
        osi_wrap = QVBoxLayout()
        osi_wrap.setSpacing(2)
        osi_hdr = QLabel("OSI LAYER")
        osi_hdr.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        osi_wrap.addWidget(osi_hdr)
        osi_row = QHBoxLayout()
        osi_row.setSpacing(3)
        self._osi_btns: dict[int, QPushButton] = {}
        for layer_num in range(1, 8):
            btn = QPushButton(str(layer_num))
            btn.setFixedSize(24, 22)
            btn.clicked.connect(lambda _c=False, ln=layer_num: self._select_by_osi(ln))
            self._osi_btns[layer_num] = btn
            osi_row.addWidget(btn)
        osi_wrap.addLayout(osi_row)
        top_layout.addLayout(osi_wrap)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter errors (MTU, DNS, 002)...")
        self.search_box.setMinimumWidth(140)
        self.search_box.setMaximumWidth(210)
        self.search_box.textChanged.connect(self._rebuild_fault_list)
        top_layout.addWidget(self.search_box)

        top_layout.addStretch()

        self.start_btn = QPushButton("▶ START")
        self.start_btn.setStyleSheet("background-color:#059669;color:white;border:none;padding:7px 12px;border-radius:6px;font-weight:bold;")
        self.start_btn.clicked.connect(self._on_start_clicked)
        top_layout.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹ STOP && RESTORE")
        self.stop_btn.setStyleSheet("background-color:#dc2626;color:white;border:none;padding:7px 12px;border-radius:6px;font-weight:bold;")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        top_layout.addWidget(self.stop_btn)

        self.reset_btn = QPushButton("↺ RESET ALL")
        self.reset_btn.setStyleSheet("background-color:#d97706;color:white;border:none;padding:7px 10px;border-radius:6px;font-weight:bold;")
        self.reset_btn.clicked.connect(self._on_reset_faults)
        top_layout.addWidget(self.reset_btn)

        self.theme_btn = QPushButton("🌙 Dark")
        self.theme_btn.clicked.connect(self._toggle_theme)
        top_layout.addWidget(self.theme_btn)

        root_layout.addWidget(topbar)

        # MAIN RESPONSIVE 3-COLUMN SPLITTER
        mid_split = QSplitter(Qt.Orientation.Horizontal)
        mid_split.setChildrenCollapsible(False)

        # LEFT SIDEBAR
        left_panel = QFrame()
        left_panel.setObjectName("CardFrame")
        left_panel.setMinimumWidth(240)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_layout.setSpacing(6)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(4)
        self._cat_buttons: dict[str, QPushButton] = {}
        for cat in ("ALL", "L1-L2", "L3-L4", "L7"):
            b = QPushButton(cat)
            b.clicked.connect(lambda _c=False, k=cat: self._set_category(k))
            self._cat_buttons[cat] = b
            cat_row.addWidget(b)
        left_layout.addLayout(cat_row)

        self.fault_scroll = QScrollArea()
        self.fault_scroll.setWidgetResizable(True)
        self.fault_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.fault_list_container = QWidget()
        self.fault_list_layout = QVBoxLayout(self.fault_list_container)
        self.fault_list_layout.setContentsMargins(0, 0, 2, 0)
        self.fault_list_layout.setSpacing(5)
        self.fault_list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.fault_scroll.setWidget(self.fault_list_container)
        left_layout.addWidget(self.fault_scroll)
        mid_split.addWidget(left_panel)

        # CENTER + BOTTOM
        center_split = QSplitter(Qt.Orientation.Vertical)
        center_split.setChildrenCollapsible(False)

        center_panel = QFrame()
        center_panel.setObjectName("CardFrame")
        c_layout = QVBoxLayout(center_panel)
        c_layout.setContentsMargins(8, 6, 8, 6)
        c_layout.setSpacing(4)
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

        # BOTTOM: Packet Flow (with PLAY/STEP/RESET) + Controller Activity Terminal
        bottom_split = QSplitter(Qt.Orientation.Horizontal)
        bottom_split.setChildrenCollapsible(False)

        pkt_panel = QFrame()
        pkt_panel.setObjectName("CardFrame")
        pkt_layout = QVBoxLayout(pkt_panel)
        pkt_layout.setContentsMargins(8, 6, 8, 6)
        pkt_layout.setSpacing(4)
        pkt_hdr_row = QHBoxLayout()
        pkt_hdr = QLabel("PACKET FLOW  ● HTTP  ● FAULT  ● HEAL")
        pkt_hdr.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
        pkt_hdr_row.addWidget(pkt_hdr)
        pkt_hdr_row.addStretch()

        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["1x", "2x", "0.5x"])
        self.speed_combo.currentTextChanged.connect(self._on_speed_change)
        pkt_hdr_row.addWidget(self.speed_combo)

        self.play_btn = QPushButton("⏸ PAUSE")
        self.play_btn.clicked.connect(self._toggle_play)
        pkt_hdr_row.addWidget(self.play_btn)

        self.step_btn = QPushButton("STEP")
        self.step_btn.clicked.connect(self.canvas.step_once)
        pkt_hdr_row.addWidget(self.step_btn)

        self.clr_pkt_btn = QPushButton("↺")
        self.clr_pkt_btn.clicked.connect(self._clear_packets)
        pkt_hdr_row.addWidget(self.clr_pkt_btn)
        pkt_layout.addLayout(pkt_hdr_row)

        self.pkt_table = QTableWidget(0, 6)
        self.pkt_table.setHorizontalHeaderLabels(["NO.", "TIME", "SOURCE", "DEST", "PROTO", "INFO"])
        self.pkt_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pkt_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.pkt_table.verticalHeader().setVisible(False)
        pkt_layout.addWidget(self.pkt_table)
        bottom_split.addWidget(pkt_panel)

        term_panel = QFrame()
        term_panel.setObjectName("CardFrame")
        term_layout = QVBoxLayout(term_panel)
        term_layout.setContentsMargins(8, 6, 8, 6)
        term_layout.setSpacing(4)
        term_hdr = QLabel("CONTROLLER SETUP && ACTIVITY TERMINAL")
        term_hdr.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
        term_layout.addWidget(term_hdr)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        term_layout.addWidget(self.log_view)
        bottom_split.addWidget(term_panel)
        bottom_split.setStretchFactor(0, 3)
        bottom_split.setStretchFactor(1, 2)

        center_split.addWidget(bottom_split)
        center_split.setStretchFactor(0, 3)
        center_split.setStretchFactor(1, 2)
        mid_split.addWidget(center_split)

        # RIGHT PANEL: Responsive Grid Specs + Fault Controls
        right_panel = QFrame()
        right_panel.setObjectName("CardFrame")
        right_panel.setMinimumWidth(240)
        r_layout = QVBoxLayout(right_panel)
        r_layout.setContentsMargins(8, 8, 8, 8)
        r_layout.setSpacing(6)

        self.ov_title = QLabel("FAULT OVERVIEW")
        self.ov_title.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        r_layout.addWidget(self.ov_title)

        self.ov_code_lbl = QLabel(self._selected_code)
        self.ov_code_lbl.setFont(QFont("Noto Sans", 11, QFont.Weight.Bold))
        self.ov_code_lbl.setWordWrap(True)
        r_layout.addWidget(self.ov_code_lbl)

        self.ov_desc = QLabel("")
        self.ov_desc.setWordWrap(True)
        self.ov_desc.setFont(QFont("Noto Sans", 8))
        r_layout.addWidget(self.ov_desc)

        self.spec_grid = QGridLayout()
        self.spec_grid.setSpacing(4)
        self._spec_vals: dict[str, QLabel] = {}
        for idx, (k, title) in enumerate([("osi", "OSI LAYER"), ("proto", "PROTOCOL"), ("port", "TARGET"), ("fwd", "IP_FORWARD"), ("mtu", "WIFI MTU"), ("svc", "TCP :8080")]):
            cell = QFrame()
            cell.setObjectName("SpecCell")
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(6, 4, 6, 4)
            cl.setSpacing(1)
            kl = QLabel(title)
            kl.setFont(QFont("Noto Sans", 7, QFont.Weight.Bold))
            vl = QLabel("--")
            vl.setFont(QFont("monospace", 8, QFont.Weight.Bold))
            cl.addWidget(kl)
            cl.addWidget(vl)
            self._spec_vals[k] = vl
            self.spec_grid.addWidget(cell, idx // 2, idx % 2)
        r_layout.addLayout(self.spec_grid)

        self.ov_rule_lbl = QLabel("")
        self.ov_rule_lbl.setWordWrap(True)
        self.ov_rule_lbl.setFont(QFont("monospace", 8))
        r_layout.addWidget(self.ov_rule_lbl)

        self.inject_sel_btn = QPushButton("⚡ INJECT FAULT")
        self.inject_sel_btn.clicked.connect(lambda: self._on_toggle_fault(self._selected_code))
        r_layout.addWidget(self.inject_sel_btn)

        mesh_hdr = QLabel("3-LAPTOP CONNECTIVITY")
        mesh_hdr.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
        r_layout.addWidget(mesh_hdr)

        self.node_mesh_lbl = QLabel("")
        self.node_mesh_lbl.setWordWrap(True)
        self.node_mesh_lbl.setFont(QFont("monospace", 8))
        r_layout.addWidget(self.node_mesh_lbl)
        r_layout.addStretch()

        mid_split.addWidget(right_panel)
        mid_split.setStretchFactor(0, 2)
        mid_split.setStretchFactor(1, 5)
        mid_split.setStretchFactor(2, 2)
        root_layout.addWidget(mid_split)

    def _apply_theme(self) -> None:
        self.canvas.set_theme(self._dark)
        if self._dark:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background-color: #0b1120; color: #e2e8f0; }
                QFrame#CardFrame { background-color: #111a2e; border: 1px solid #233252; border-radius: 8px; }
                QFrame#SpecCell { background-color: #090f1d; border: 1px dashed #334155; border-radius: 6px; }
                QLineEdit, QComboBox { background-color: #090f1d; border: 1px solid #334155; border-radius: 5px; padding: 4px 7px; color: #e2e8f0; }
                QPushButton { background-color: #1e293b; border: 1px solid #334155; border-radius: 5px; padding: 5px 9px; color: #e2e8f0; font-weight: bold; }
                QPushButton:hover { background-color: #334155; }
                QTableWidget { background-color: #090f1d; color: #cbd5e1; gridline-color: #1e293b; font-family: monospace; font-size: 11px; border: none; }
                QHeaderView::section { background-color: #13203b; color: #94a3b8; border: 1px solid #233252; padding: 3px; font-weight: bold; }
                QTextEdit { background-color: #070b14; border: 1px solid #1e293b; border-radius: 6px; color: #a7f3d0; font-family: monospace; font-size: 11px; }
                """
            )
            self.theme_btn.setText("☀ Light")
        else:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background-color: #eef2f7; color: #0f172a; }
                QFrame#CardFrame { background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; }
                QFrame#SpecCell { background-color: #f8fafc; border: 1px dashed #94a3b8; border-radius: 6px; }
                QLineEdit, QComboBox { background-color: #f8fafc; border: 1px solid #cbd5e1; border-radius: 5px; padding: 4px 7px; color: #0f172a; }
                QPushButton { background-color: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 5px; padding: 5px 9px; color: #1e293b; font-weight: bold; }
                QPushButton:hover { background-color: #e2e8f0; }
                QTableWidget { background-color: #ffffff; color: #0f172a; gridline-color: #e2e8f0; font-family: monospace; font-size: 11px; border: none; }
                QHeaderView::section { background-color: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; padding: 3px; font-weight: bold; }
                QTextEdit { background-color: #0f172a; border: 1px solid #cbd5e1; border-radius: 6px; color: #a7f3d0; font-family: monospace; font-size: 11px; }
                """
            )
            self.theme_btn.setText("🌙 Dark")
        self._update_active_tabs()
        self._update_osi_bar()

    def _toggle_theme(self) -> None:
        self._dark = not self._dark
        self._apply_theme()

    def _on_speed_change(self, txt: str) -> None:
        spd = float(txt.replace("x", ""))
        self.canvas.set_playback(self._playing, spd)

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self.play_btn.setText("⏸ PAUSE" if self._playing else "▶ PLAY")
        self.canvas.set_playback(self._playing)

    def _clear_packets(self) -> None:
        self._packet_rows.clear()
        self._packet_seq = 0
        self.pkt_table.setRowCount(0)

    def _switch_view(self, mode: str) -> None:
        self.canvas.set_view_mode(mode)
        self._update_active_tabs()

    def _set_category(self, cat: str) -> None:
        self._category = cat
        self._update_active_tabs()
        self._rebuild_fault_list()

    def _select_by_osi(self, layer_num: int) -> None:
        for fault in FAULTS:
            if fault["osi_num"] == layer_num:
                self._select_fault(fault["code"])
                return

    def _update_active_tabs(self) -> None:
        acc = "#38bdf8" if self._dark else "#1d4ed8"
        fg = "#0f172a" if self._dark else "#ffffff"
        for cat, b in self._cat_buttons.items():
            if cat == self._category:
                b.setStyleSheet(f"background-color:{acc};color:{fg};border:none;border-radius:5px;padding:4px;font-weight:bold;")
            else:
                b.setStyleSheet("")
        mode = self.canvas._view_mode
        self.net_view_btn.setStyleSheet(f"background-color:{acc};color:{fg};border:none;" if mode == "NETWORK" else "")
        self.seq_view_btn.setStyleSheet(f"background-color:{acc};color:{fg};border:none;" if mode == "SEQUENCE" else "")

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
            border = "#dc2626" if is_active else ("#1d4ed8" if is_selected else "#94a3b8")
            bg = ("#450a0a" if self._dark else "#fee2e2") if is_active else (
                ("#172554" if self._dark else "#eff6ff") if is_selected else "transparent"
            )
            card.setStyleSheet(f"QFrame {{ border: 1px dashed {border}; border-radius: 6px; background-color: {bg}; padding: 3px; }}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(5, 4, 5, 4)
            cl.setSpacing(2)

            row_btn = QPushButton(f"{'● ' if is_active else '○ '}{fault['name']} ({fault['osi']})")
            row_btn.setStyleSheet("text-align:left;border:none;background:transparent;font-weight:bold;padding:2px;")
            row_btn.clicked.connect(lambda _c=False, fc=code: self._select_fault(fc))
            cl.addWidget(row_btn)

            if is_selected:
                for step in fault["steps"]:
                    sl = QLabel(step)
                    sl.setWordWrap(True)
                    sl.setFont(QFont("Noto Sans", 7))
                    cl.addWidget(sl)
                act_btn = QPushButton("✓ Heal Fault" if is_active else "⚡ Inject Fault")
                act_btn.setEnabled(self.canvas._ctrl_up)
                act_btn.setStyleSheet(
                    f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:4px;border-radius:4px;"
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
        for n, btn in self._osi_btns.items():
            if n == osi_num:
                col = "#dc2626" if is_fault else "#1d4ed8"
                btn.setStyleSheet(f"background-color:{col};color:white;border:none;border-radius:4px;font-weight:bold;")
            else:
                bg = "#1e293b" if self._dark else "#e2e8f0"
                fg = "#94a3b8" if self._dark else "#475569"
                btn.setStyleSheet(f"background-color:{bg};color:{fg};border:none;border-radius:4px;font-weight:bold;")

    def _update_inspector(self) -> None:
        fault = FAULT_BY_CODE.get(self._selected_code, FAULTS[0])
        is_active = self._selected_code in self._active_faults
        self.ov_code_lbl.setText(f"{fault['code']} — {fault['name']}")
        self.ov_desc.setText(fault["summary"])
        self._spec_vals["osi"].setText(fault["osi"])
        self._spec_vals["proto"].setText(fault["proto"])
        self._spec_vals["port"].setText(fault["port"])
        self.ov_rule_lbl.setText(f"Rule: {fault['rule']}")
        self.inject_sel_btn.setEnabled(self.canvas._ctrl_up)
        self.inject_sel_btn.setText(f"{'✓ HEAL' if is_active else '⚡ INJECT'} {fault['code']}")
        self.inject_sel_btn.setStyleSheet(
            f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:7px;border-radius:6px;font-weight:bold;"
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
        if not self.canvas._ctrl_up:
            self.log_signal.emit("[INFO] Controller not running; click ▶ START first.")
            return

        def worker() -> None:
            try:
                self._api.reset_all()
                self.log_signal.emit("[OK] All active faults cleared.")
            except Exception as exc:
                self.log_signal.emit(f"[ERROR] Reset failed: {exc}")

        self._run_async(worker)

    def _on_toggle_fault(self, code: str) -> None:
        if not self.canvas._ctrl_up:
            self.log_signal.emit(f"[INFO] Click ▶ START first before injecting {code}.")
            return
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

        prev_ctrl = self.canvas._ctrl_up
        prev_faults = set(self._active_faults)
        active = set((data or {}).get("active_faults") or [])
        self._active_faults = active

        self.canvas.update_state(brain_up, ctrl_up, edge is not None, active, self._selected_code)

        if active != prev_faults or ctrl_up != prev_ctrl:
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

        edge_txt = f"CONNECTED ({edge.get('edge_alarm')})" if edge else "WAITING"
        self.node_mesh_lbl.setText(
            f"Brain ({self._brain_ip}): {'CONNECTED' if brain_up else 'WAITING'}\n"
            f"Ctrl  ({self._ctrl_ip}): {'RUNNING' if ctrl_up else 'STOPPED'}\n"
            f"Edge  ({self._edge_ip}): {edge_txt}"
        )

        if data:
            self._spec_vals["fwd"].setText(str(data.get("ip_forward")))
            self._spec_vals["mtu"].setText(str(data.get("wifi_mtu")))
            self._spec_vals["svc"].setText("UP" if data.get("telecom_port_up") else "DOWN")
        else:
            self._spec_vals["fwd"].setText("--")
            self._spec_vals["mtu"].setText("--")
            self._spec_vals["svc"].setText("--")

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
