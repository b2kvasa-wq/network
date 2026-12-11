"""Real-Time Protocol-Explorer PyQt6 Desktop App for Laptop 2 (Error Controller)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QFont,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPolygonF,
    QShortcut,
    QWheelEvent,
)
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
            "2. Transit packets blocked (.20 -> .30)",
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
    """Figma-style infinite pan/zoom Protocol-Explorer canvas for the 3 laptops."""

    zoom_changed = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._phase = 0.0
        self._dash_offset = 0.0
        self._workflow_step = 0
        self._playing = True
        self._speed = 1.0
        self._view_mode = "NETWORK"
        self._dark = False

        # Figma-style viewport transform (pan & zoom)
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._drag_last: QPointF | None = None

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

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        new_zoom = max(0.4, min(2.8, self._zoom * factor))
        if abs(new_zoom - self._zoom) < 1e-4:
            return
        pt = anchor if anchor is not None else QPointF(self.width() * 0.5, self.height() * 0.5)
        world_x = (pt.x() - self.width() * 0.5 - self._pan.x()) / self._zoom
        world_y = (pt.y() - self.height() * 0.5 - self._pan.y()) / self._zoom
        self._zoom = new_zoom
        self._pan = QPointF(
            pt.x() - self.width() * 0.5 - world_x * self._zoom,
            pt.y() - self.height() * 0.5 - world_y * self._zoom,
        )
        self.zoom_changed.emit(int(round(self._zoom * 100)))
        self.update()

    def reset_view(self) -> None:
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self.zoom_changed.emit(100)
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta != 0:
            factor = 1.12 if delta > 0 else (1.0 / 1.12)
            self.zoom_by(factor, event.position())
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_last is not None:
            delta = event.position() - self._drag_last
            self._pan += delta
            self._drag_last = event.position()
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_last = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()

    def step_once(self) -> None:
        self._advance_animation(0.18, 3.2)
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

    def _advance_animation(self, dp: float, dd: float) -> None:
        prev = self._phase
        self._phase = (self._phase + dp) % 1.0
        self._dash_offset = (self._dash_offset - dd) % 24.0
        if self._phase < prev:
            self._workflow_step = (self._workflow_step + 1) % 5

    def tick(self) -> int:
        """Advance animation when Controller is running and playing; returns workflow step."""
        if not self._playing or not self._ctrl_up:
            return self._workflow_step
        base_speed = 0.015 * self._speed
        if "LAT-HIGH-003" in self._active_faults or "CONG-Q-004" in self._active_faults:
            base_speed *= 0.38
        self._advance_animation(base_speed, 1.2 * self._speed)
        self.update()
        return self._workflow_step

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        bg = QColor("#0b1324") if self._dark else QColor("#ffffff")
        grid_col = QColor("#162238") if self._dark else QColor("#e2e8f0")
        line_col = QColor("#38bdf8") if self._dark else QColor("#1e3a8a")
        text_col = QColor("#e2e8f0") if self._dark else QColor("#0f172a")
        muted_col = QColor("#94a3b8") if self._dark else QColor("#475569")
        card_bg = QColor("#13203b") if self._dark else QColor("#f8fafc")
        shade_col = QColor("#1e293b") if self._dark else QColor("#dbeafe")

        p.fillRect(0, 0, w, h, bg)

        # 2:1 Isometric diamond blueprint grid (scales & pans with Figma camera)
        iso_step = max(22.0, 44.0 * self._zoom)
        p.setPen(QPen(grid_col, 1.0))
        cx0 = w * 0.5 + self._pan.x()
        cy0 = h * 0.5 + self._pan.y()
        span = w + h * 2.0
        n_lines = int(span / iso_step) + 4
        for idx in range(-n_lines, n_lines + 1):
            off = idx * iso_step
            # Diagonal +26.5 deg (slope +0.5) and -26.5 deg (slope -0.5)
            p.drawLine(QPointF(cx0 - span, cy0 + off - span * 0.5), QPointF(cx0 + span, cy0 + off + span * 0.5))
            p.drawLine(QPointF(cx0 - span, cy0 + off + span * 0.5), QPointF(cx0 + span, cy0 + off - span * 0.5))

        # Live workflow status ribbon pinned cleanly at top-left
        running = self._ctrl_up
        if not running:
            wf_txt = "WORKFLOW IDLE — Click ▶ START (Drag to pan • Scroll to zoom)"
            wf_col = muted_col
        elif self._active_faults:
            active_code = sorted(self._active_faults)[0]
            steps = FAULT_BY_CODE.get(active_code, FAULTS[0])["steps"]
            wf_txt = f"ACTIVE WORKFLOW [{active_code}]: {steps[self._workflow_step % len(steps)]}"
            wf_col = QColor("#dc2626")
        else:
            healthy_steps = [
                "1. Brain (:8000) probing Controller & Edge every 2s",
                "2. Controller (.20) forwarding transit packets (ip_forward=1)",
                "3. Edge Tower (.30) responding on :8080 & DNS :53",
                "4. Out-of-Band /health telemetry verified (0% loss)",
                "5. All 3 laptops synchronized — ready for fault injection",
            ]
            wf_txt = f"LIVE WORKFLOW [HEALTHY]: {healthy_steps[self._workflow_step % len(healthy_steps)]}"
            wf_col = QColor("#059669")

        p.setPen(wf_col)
        p.setFont(QFont("monospace", 8, QFont.Weight.Bold))
        p.drawText(QRectF(12, 6, w - 24, 18), Qt.AlignmentFlag.AlignLeft, wf_txt)

        # Apply Figma world transform centered in canvas
        p.save()
        p.translate(cx0, cy0)
        p.scale(self._zoom, self._zoom)
        p.translate(-w * 0.5, -h * 0.5)

        if self._view_mode == "SEQUENCE":
            self._paint_sequence(p, w, h, line_col, text_col, muted_col, card_bg)
        else:
            self._paint_network(p, w, h, line_col, text_col, muted_col, card_bg, shade_col)

        p.restore()

    @staticmethod
    def _draw_arrow_head(p: QPainter, tip: QPointF, dx: float, dy: float, col: QColor) -> None:
        length = max(1e-6, (dx * dx + dy * dy) ** 0.5)
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        base = QPointF(tip.x() - ux * 8.0, tip.y() - uy * 8.0)
        tri = QPolygonF([
            tip,
            QPointF(base.x() + nx * 4.0, base.y() + ny * 4.0),
            QPointF(base.x() - nx * 4.0, base.y() - ny * 4.0),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(col))
        p.drawPolygon(tri)

    def _draw_bidirectional_flow(
        self,
        p: QPainter,
        a: QPointF,
        b: QPointF,
        fwd_col: QColor,
        rev_col: QColor,
        animating: bool,
        pkt_fwd: QColor,
        pkt_rev: QColor,
        drop_mid: bool = False,
    ) -> None:
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = max(1e-6, (dx * dx + dy * dy) ** 0.5)
        nx, ny = (-dy / length) * 7.0, (dx / length) * 7.0

        # Parallel forward & return dashed paths
        f1, f2 = QPointF(a.x() + nx, a.y() + ny), QPointF(b.x() + nx, b.y() + ny)
        r1, r2 = QPointF(b.x() - nx, b.y() - ny), QPointF(a.x() - nx, a.y() - ny)

        for p_start, p_end, col, sign in ((f1, f2, fwd_col, 1.0), (r1, r2, rev_col, 1.0)):
            pen = QPen(col, 1.8, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([6, 5])
            if animating:
                pen.setDashOffset(self._dash_offset * sign)
            p.setPen(pen)
            p.drawLine(p_start, p_end)
            self._draw_arrow_head(p, p_end, p_end.x() - p_start.x(), p_end.y() - p_start.y(), col)

        if not animating:
            return

        if drop_mid and self._phase > 0.52:
            mx = f1.x() + 0.52 * (f2.x() - f1.x())
            my = f1.y() + 0.52 * (f2.y() - f1.y()) + (self._phase - 0.52) * 42
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#dc2626")))
            p.drawEllipse(QPointF(mx, my), 4.8, 4.8)
        else:
            fx = f1.x() + self._phase * (f2.x() - f1.x())
            fy = f1.y() + self._phase * (f2.y() - f1.y())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(pkt_fwd))
            p.drawEllipse(QPointF(fx, fy), 4.8, 4.8)

            rx = r1.x() + self._phase * (r2.x() - r1.x())
            ry = r1.y() + self._phase * (r2.y() - r1.y())
            p.setBrush(QBrush(pkt_rev))
            p.drawEllipse(QPointF(rx, ry), 4.4, 4.4)

    def _draw_blueprint_laptop(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, shade: QColor, up: bool) -> None:
        # Detailed isometric laptop matching reference blueprint style
        p.setPen(QPen(stroke, 2.0))
        p.setBrush(QBrush(fill))
        base = QPolygonF([QPointF(cx - 46, cy + 12), QPointF(cx + 6, cy - 12), QPointF(cx + 50, cy + 10), QPointF(cx - 2, cy + 34)])
        p.drawPolygon(base)
        p.setBrush(QBrush(shade))
        screen_outer = QPolygonF([QPointF(cx - 42, cy + 8), QPointF(cx - 42, cy - 38), QPointF(cx + 8, cy - 60), QPointF(cx + 8, cy - 14)])
        p.drawPolygon(screen_outer)
        p.setBrush(QBrush(fill))
        screen_inner = QPolygonF([QPointF(cx - 37, cy + 2), QPointF(cx - 37, cy - 32), QPointF(cx + 3, cy - 50), QPointF(cx + 3, cy - 16)])
        p.drawPolygon(screen_inner)
        # Keyboard lines & status dot
        p.setPen(QPen(stroke, 1.1))
        for k in range(3):
            p.drawLine(QPointF(cx - 24 + k * 9, cy + 12 - k * 3), QPointF(cx + 12 + k * 9, cy + 26 - k * 3))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#10b981") if up else QColor("#94a3b8")))
        p.drawEllipse(QPointF(cx + 18, cy - 48), 5, 5)

    def _draw_blueprint_router(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, shade: QColor) -> None:
        # Detailed isometric router with antenna & LEDs
        p.setPen(QPen(stroke, 2.1))
        p.setBrush(QBrush(fill))
        top = QPolygonF([QPointF(cx - 44, cy - 6), QPointF(cx, cy - 26), QPointF(cx + 44, cy - 6), QPointF(cx, cy + 14)])
        p.drawPolygon(top)
        p.setBrush(QBrush(shade))
        left_face = QPolygonF([QPointF(cx - 44, cy - 6), QPointF(cx, cy + 14), QPointF(cx, cy + 32), QPointF(cx - 44, cy + 12)])
        p.drawPolygon(left_face)
        p.setBrush(QBrush(fill))
        right_face = QPolygonF([QPointF(cx, cy + 14), QPointF(cx + 44, cy - 6), QPointF(cx + 44, cy + 12), QPointF(cx, cy + 32)])
        p.drawPolygon(right_face)
        # Antenna + top ports
        p.setPen(QPen(stroke, 2.2))
        p.drawLine(QPointF(cx + 12, cy - 18), QPointF(cx + 12, cy - 48))
        p.setBrush(QBrush(stroke))
        p.drawEllipse(QPointF(cx + 12, cy - 50), 3.5, 3.5)
        p.setPen(QPen(stroke, 1.3))
        for i in range(4):
            p.drawRect(QRectF(cx - 18 + i * 7, cy - 10 + i * 3, 4, 2.5))

    def _draw_blueprint_server(self, p: QPainter, cx: float, cy: float, stroke: QColor, fill: QColor, shade: QColor, up: bool) -> None:
        # Detailed isometric edge tower/server rack
        p.setPen(QPen(stroke, 2.0))
        p.setBrush(QBrush(fill))
        top = QPolygonF([QPointF(cx - 28, cy - 32), QPointF(cx + 6, cy - 48), QPointF(cx + 38, cy - 32), QPointF(cx + 4, cy - 16)])
        p.drawPolygon(top)
        p.setBrush(QBrush(shade))
        left_face = QPolygonF([QPointF(cx - 28, cy - 32), QPointF(cx + 4, cy - 16), QPointF(cx + 4, cy + 28), QPointF(cx - 28, cy + 12)])
        p.drawPolygon(left_face)
        p.setBrush(QBrush(fill))
        right_face = QPolygonF([QPointF(cx + 4, cy - 16), QPointF(cx + 38, cy - 32), QPointF(cx + 38, cy + 12), QPointF(cx + 4, cy + 28)])
        p.drawPolygon(right_face)
        # Rack bay lines + live LED
        p.setPen(QPen(stroke, 1.2))
        for r in range(3):
            y_off = r * 11
            p.drawLine(QPointF(cx - 22, cy - 20 + y_off), QPointF(cx - 2, cy - 10 + y_off))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#10b981") if up else QColor("#94a3b8")))
        p.drawEllipse(QPointF(cx + 44, cy - 38), 5, 5)

    def _paint_network(self, p: QPainter, w: int, h: int, line_col: QColor, text_col: QColor, muted_col: QColor, card_bg: QColor, shade_col: QColor) -> None:
        # Isometric diagonal layout (NO dashed boxes — clean icons directly on grid!)
        c1 = QPointF(w * 0.17, h * 0.64)  # Laptop 1: Brain NOC (bottom-left)
        c2 = QPointF(w * 0.50, h * 0.48)  # Laptop 2: Controller Router (center)
        c3 = QPointF(w * 0.83, h * 0.34)  # Laptop 3: Edge Tower (top-right)

        running = self._ctrl_up
        blocked = bool(self._active_faults & {"LINK-DOWN-001", "BGP-ROUTE-FLAP-007"})
        pkt_drop = "PKT-DROP-002" in self._active_faults
        mtu_err = "CFG-MTU-MISMATCH-010" in self._active_faults
        degraded = bool(self._active_faults & {"PKT-DROP-002", "LAT-HIGH-003", "CONG-Q-004", "CFG-MTU-MISMATCH-010", "DNS-TIMEOUT-005", "DHCP-EXHAUST-006", "IF-ADMIN-DOWN-009"})

        idle_col = QColor("#94a3b8")
        hop1_col = (QColor("#1d4ed8") if self._ctrl_up else idle_col) if running else idle_col
        hop2_col = (QColor("#dc2626") if blocked else (QColor("#d97706") if degraded else QColor("#1d4ed8"))) if running else idle_col
        ret_col = (QColor("#059669") if not degraded and not blocked else hop2_col) if running else idle_col

        # Parallel bidirectional dashed arrows along the 2:1 isometric diagonal
        self._draw_bidirectional_flow(
            p,
            QPointF(c1.x() + 52, c1.y() - 16),
            QPointF(c2.x() - 48, c2.y() + 6),
            hop1_col,
            QColor("#059669") if running else idle_col,
            running,
            QColor("#1d4ed8"),
            QColor("#059669"),
        )
        self._draw_bidirectional_flow(
            p,
            QPointF(c2.x() + 48, c2.y() - 8),
            QPointF(c3.x() - 36, c3.y() + 14),
            hop2_col,
            ret_col,
            running and not blocked,
            QColor("#d97706") if degraded else QColor("#1d4ed8"),
            QColor("#059669") if not degraded else QColor("#d97706"),
            drop_mid=(pkt_drop or mtu_err),
        )

        # Out-of-Band :9100 management channel indicator
        oob_pen = QPen(QColor("#0284c7") if running else idle_col, 1.3, Qt.PenStyle.CustomDashLine)
        oob_pen.setDashPattern([4, 4])
        if running:
            oob_pen.setDashOffset(self._dash_offset)
        p.setPen(oob_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(c1.x() + 10, c2.y() - 84, (c2.x() - c1.x()) - 20, 72), 20 * 16, 140 * 16)
        p.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        p.drawText(QRectF(c1.x(), c2.y() - 98, c2.x() - c1.x(), 14), Qt.AlignmentFlag.AlignCenter, "OOB :9100 (EXEMPT)")

        if running and blocked:
            bx, by = (c2.x() + 48 + c3.x() - 36) * 0.5, (c2.y() + c3.y()) * 0.5
            p.setPen(QPen(QColor("#dc2626"), 3))
            p.drawLine(QPointF(bx - 8, by - 12), QPointF(bx + 8, by + 12))
            p.drawLine(QPointF(bx + 8, by - 12), QPointF(bx - 8, by + 12))

        # Draw crisp isometric hardware icons
        active_str = ", ".join(sorted(self._active_faults)) if self._active_faults else ""
        self._draw_blueprint_laptop(p, c1.x(), c1.y(), line_col, card_bg, shade_col, self._brain_up)
        self._draw_blueprint_router(p, c2.x(), c2.y(), QColor("#dc2626") if active_str else line_col, card_bg, shade_col)
        self._draw_blueprint_server(p, c3.x(), c3.y(), hop2_col if running else line_col, card_bg, shade_col, self._edge_up)

        # Clean labels underneath each node (Original Name + IP + Active Error Name)
        labels = [
            (c1.x(), c1.y() + 40, "Laptop 1: Brain NOC", f"{self._brain_ip} • {'CONNECTED' if self._brain_up else ('READY' if running else 'STANDBY')}", False),
            (c2.x(), c2.y() + 38, "Laptop 2: Controller", f"{self._ctrl_ip} • ERR: {active_str}" if active_str else f"{self._ctrl_ip} • {'RUNNING' if running else 'STOPPED'}", bool(active_str)),
            (c3.x(), c3.y() + 34, "Laptop 3: Edge Tower", f"{self._edge_ip} • CASCADE: {active_str}" if active_str else f"{self._edge_ip} • {'CONNECTED' if self._edge_up else 'STANDBY'}", bool(active_str)),
        ]
        for lx, ly, title, sub, is_err in labels:
            p.setPen(text_col)
            p.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
            p.drawText(QRectF(lx - 90, ly, 180, 16), Qt.AlignmentFlag.AlignCenter, title)
            p.setPen(QColor("#dc2626") if is_err else muted_col)
            p.setFont(QFont("monospace", 8, QFont.Weight.Bold if is_err else QFont.Weight.Normal))
            p.drawText(QRectF(lx - 110, ly + 15, 220, 15), Qt.AlignmentFlag.AlignCenter, sub)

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
        running = self._ctrl_up
        msgs = [
            (0, 1, "GET /health (:9100) [OOB Exempt]", QColor("#0284c7") if running else muted_col),
            (0, 2, f"Probe {fault['proto']} -> Edge", QColor("#dc2626") if is_active else (QColor("#059669") if running else muted_col)),
            (2, 1, f"ERR: {fault['code']}" if is_active else "200 OK / EDGE-TOWER-402-OK", QColor("#d97706") if is_active else (QColor("#059669") if running else muted_col)),
            (0, 1, f"POST /heal/{fault['code']}", QColor("#7c3aed") if running else muted_col),
        ]
        for idx, (s_i, d_i, label, col) in enumerate(msgs):
            y = 66 + idx * 42
            sx, dx = lanes[s_i][0], lanes[d_i][0]
            pen = QPen(col, 2.0, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([6, 4])
            if running:
                pen.setDashOffset(self._dash_offset)
            p.setPen(pen)
            p.drawLine(QPointF(sx, y), QPointF(dx, y))
            self._draw_arrow_head(p, QPointF(dx, y), dx - sx, 0.0, col)
            if running:
                px = sx + self._phase * (dx - sx)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(col))
                p.drawEllipse(QPointF(px, y), 4.5, 4.5)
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
        self._expanded_code: str | None = "CFG-MTU-MISMATCH-010"
        self._category: str = "ALL"
        self._dark = False
        self._playing = True
        self._poll_busy = False
        self._packet_seq = 0
        self._packet_rows: deque[tuple[str, str, str, str, str, str]] = deque(maxlen=40)
        self._last_snapshot_sig: tuple[Any, ...] | None = None
        self._last_wf_step = -1

        self.setWindowTitle("System 2 — Error Controller PC 2 (NOC Protocol Explorer)")
        self.resize(1220, 760)
        self.setMinimumSize(940, 640)
        self._build_ui()

        self.log_signal.connect(self._append_log)
        self.mesh_signal.connect(self._apply_mesh_snapshot)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_anim_tick)
        self._anim_timer.start()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self._schedule_refresh)
        self._poll_timer.start()

        self._apply_theme()
        self._rebuild_fault_list()
        self._update_inspector()
        self._update_button_states(False)
        self._schedule_refresh()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(8, 6, 8, 6)
        root_layout.setSpacing(6)

        # COMPACT TOP BAR (Fixed vertical height so it never stretches)
        topbar = QFrame()
        topbar.setObjectName("CardFrame")
        topbar.setFixedHeight(56)
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(10, 4, 10, 4)
        top_layout.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        self.title_lbl = QLabel("NOC FAULT EXPLORER — SYSTEM 2")
        self.title_lbl.setFont(QFont("Noto Sans", 11, QFont.Weight.Bold))
        self.sub_lbl = QLabel(f"Error Controller ({self._ctrl_ip}) • Real OS Fault Injector")
        self.sub_lbl.setFont(QFont("Noto Sans", 8))
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.sub_lbl)
        top_layout.addLayout(title_col)

        osi_wrap = QVBoxLayout()
        osi_wrap.setSpacing(2)
        osi_top_row = QHBoxLayout()
        osi_hdr = QLabel("OSI LAYER")
        osi_hdr.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        self.osi_name_lbl = QLabel("DATA LINK")
        self.osi_name_lbl.setFont(QFont("monospace", 7, QFont.Weight.Bold))
        self.osi_name_lbl.setStyleSheet("color:#1d4ed8;")
        osi_top_row.addWidget(osi_hdr)
        osi_top_row.addStretch()
        osi_top_row.addWidget(self.osi_name_lbl)
        osi_wrap.addLayout(osi_top_row)
        osi_row = QHBoxLayout()
        osi_row.setSpacing(3)
        self._osi_btns: dict[int, QPushButton] = {}
        for layer_num in range(1, 8):
            btn = QPushButton(str(layer_num))
            btn.setFixedSize(22, 20)
            btn.clicked.connect(lambda _c=False, ln=layer_num: self._select_by_osi(ln))
            self._osi_btns[layer_num] = btn
            osi_row.addWidget(btn)
        osi_wrap.addLayout(osi_row)
        top_layout.addLayout(osi_wrap)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter errors... (Ctrl+K)")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setFixedWidth(195)
        self.search_box.textChanged.connect(self._rebuild_fault_list)
        top_layout.addWidget(self.search_box)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self.search_box.setFocus)

        top_layout.addStretch()

        self.start_btn = QPushButton("▶ START")
        self.start_btn.setMinimumWidth(98)
        self.start_btn.clicked.connect(self._on_start_clicked)
        top_layout.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹ STOP && RESTORE")
        self.stop_btn.setMinimumWidth(128)
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        top_layout.addWidget(self.stop_btn)

        self.reset_btn = QPushButton("↺ RESET ALL")
        self.reset_btn.setMinimumWidth(94)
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
        left_panel.setMinimumWidth(250)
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

        c_top.addSpacing(8)
        zoom_out_btn = QPushButton("−")
        zoom_out_btn.setFixedWidth(28)
        self.zoom_lbl = QPushButton("100%")
        self.zoom_lbl.setFixedWidth(54)
        zoom_in_btn = QPushButton("+")
        zoom_in_btn.setFixedWidth(28)
        fit_btn = QPushButton("Fit")
        c_top.addWidget(zoom_out_btn)
        c_top.addWidget(self.zoom_lbl)
        c_top.addWidget(zoom_in_btn)
        c_top.addWidget(fit_btn)

        c_top.addStretch()
        self.status_pill = QLabel("STATUS: STOPPED")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_pill.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.status_pill.setFont(QFont("monospace", 9, QFont.Weight.Bold))
        c_top.addWidget(self.status_pill)
        c_layout.addLayout(c_top)

        self.canvas = TopologyCanvas()
        self.canvas.set_ips(self._brain_ip, self._ctrl_ip, self._edge_ip)
        zoom_out_btn.clicked.connect(lambda: self.canvas.zoom_by(1.0 / 1.15))
        zoom_in_btn.clicked.connect(lambda: self.canvas.zoom_by(1.15))
        self.zoom_lbl.clicked.connect(self.canvas.reset_view)
        fit_btn.clicked.connect(self.canvas.reset_view)
        self.canvas.zoom_changed.connect(lambda pct: self.zoom_lbl.setText(f"{pct}%"))
        c_layout.addWidget(self.canvas)
        center_split.addWidget(center_panel)

        # BOTTOM: Packet Flow + Controller Setup & Activity Terminal
        bottom_split = QSplitter(Qt.Orientation.Horizontal)
        bottom_split.setChildrenCollapsible(False)

        pkt_panel = QFrame()
        pkt_panel.setObjectName("CardFrame")
        pkt_layout = QVBoxLayout(pkt_panel)
        pkt_layout.setContentsMargins(8, 6, 8, 6)
        pkt_layout.setSpacing(4)
        pkt_hdr_row = QHBoxLayout()
        pkt_hdr = QLabel("PACKET FLOW")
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
        term_hdr_row = QHBoxLayout()
        term_hdr = QLabel("CONTROLLER SETUP & ACTIVITY TERMINAL")
        term_hdr.setFont(QFont("Noto Sans", 8, QFont.Weight.Bold))
        term_hdr_row.addWidget(term_hdr)
        term_hdr_row.addStretch()
        clr_log_btn = QPushButton("Clear")
        clr_log_btn.clicked.connect(lambda: self.log_view.clear())
        term_hdr_row.addWidget(clr_log_btn)
        term_layout.addLayout(term_hdr_row)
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

        # RIGHT PANEL (Scrollable so specs & 3-laptop connectivity never clip)
        right_panel = QFrame()
        right_panel.setObjectName("CardFrame")
        right_panel.setMinimumWidth(250)
        r_outer = QVBoxLayout(right_panel)
        r_outer.setContentsMargins(6, 6, 6, 6)
        r_scroll = QScrollArea()
        r_scroll.setWidgetResizable(True)
        r_scroll.setFrameShape(QFrame.Shape.NoFrame)
        r_inner = QWidget()
        r_layout = QVBoxLayout(r_inner)
        r_layout.setContentsMargins(4, 4, 4, 4)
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
        r_scroll.setWidget(r_inner)
        r_outer.addWidget(r_scroll)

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
                QPushButton:disabled { background-color: #1e293b; color: #64748b; border-color: #1e293b; }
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
                QPushButton:disabled { background-color: #e2e8f0; color: #94a3b8; border-color: #cbd5e1; }
                QTableWidget { background-color: #ffffff; color: #0f172a; gridline-color: #e2e8f0; font-family: monospace; font-size: 11px; border: none; }
                QHeaderView::section { background-color: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; padding: 3px; font-weight: bold; }
                QTextEdit { background-color: #0f172a; border: 1px solid #cbd5e1; border-radius: 6px; color: #a7f3d0; font-family: monospace; font-size: 11px; }
                """
            )
            self.theme_btn.setText("🌙 Dark")
        self._update_active_tabs()
        self._update_osi_bar()
        self._update_button_states(self.canvas._ctrl_up)

    def _update_button_states(self, ctrl_up: bool) -> None:
        """Enforce standard universal button enable/disable rules."""
        self.start_btn.setEnabled(not ctrl_up)
        self.start_btn.setText("✓ RUNNING" if ctrl_up else "▶ START")
        self.start_btn.setStyleSheet(
            "background-color:#065f46;color:#a7f3d0;border:none;padding:6px 12px;border-radius:5px;font-weight:bold;"
            if ctrl_up
            else "background-color:#059669;color:white;border:none;padding:6px 12px;border-radius:5px;font-weight:bold;"
        )
        self.stop_btn.setEnabled(ctrl_up)
        self.stop_btn.setStyleSheet(
            "background-color:#dc2626;color:white;border:none;padding:6px 12px;border-radius:5px;font-weight:bold;"
            if ctrl_up
            else ""
        )
        has_faults = bool(self._active_faults)
        self.reset_btn.setEnabled(ctrl_up and has_faults)
        self.reset_btn.setStyleSheet(
            "background-color:#d97706;color:white;border:none;padding:6px 10px;border-radius:5px;font-weight:bold;"
            if (ctrl_up and has_faults)
            else ""
        )
        self.inject_sel_btn.setEnabled(ctrl_up)

    def _toggle_theme(self) -> None:
        self._dark = not self._dark
        self._apply_theme()

    def _on_speed_change(self, txt: str) -> None:
        self.canvas.set_playback(self._playing, float(txt.replace("x", "")))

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
                self._expanded_code = fault["code"]
                self._selected_code = fault["code"]
                self._rebuild_fault_list()
                self._update_inspector()
                return

    def _update_active_tabs(self) -> None:
        acc = "#38bdf8" if self._dark else "#1d4ed8"
        fg = "#0f172a" if self._dark else "#ffffff"
        for cat, b in self._cat_buttons.items():
            b.setStyleSheet(f"background-color:{acc};color:{fg};border:none;border-radius:5px;padding:4px;font-weight:bold;" if cat == self._category else "")
        mode = self.canvas._view_mode
        self.net_view_btn.setStyleSheet(f"background-color:{acc};color:{fg};border:none;" if mode == "NETWORK" else "")
        self.seq_view_btn.setStyleSheet(f"background-color:{acc};color:{fg};border:none;" if mode == "SEQUENCE" else "")

    def _toggle_accordion(self, code: str) -> None:
        """Universal accordion logic: click to open, click again to close."""
        self._selected_code = code
        self._expanded_code = None if self._expanded_code == code else code
        self._rebuild_fault_list()
        self._update_inspector()

    def _rebuild_fault_list(self) -> None:
        while self.fault_list_layout.count():
            item = self.fault_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        query = self.search_box.text().strip().lower()
        wf_step = self.canvas._workflow_step
        for fault in FAULTS:
            if self._category != "ALL" and fault["cat"] != self._category:
                continue
            if query and query not in f"{fault['code']} {fault['name']} {fault['osi']}".lower():
                continue

            code = fault["code"]
            is_expanded = code == self._expanded_code
            is_active = code in self._active_faults

            card = QFrame()
            card.setObjectName("FaultCard")
            border = "#dc2626" if is_active else ("#1d4ed8" if is_expanded else "#94a3b8")
            bg = ("#450a0a" if self._dark else "#fee2e2") if is_active else (
                ("#172554" if self._dark else "#eff6ff") if is_expanded else "transparent"
            )
            card.setStyleSheet(f"QFrame#FaultCard {{ border: 1px dashed {border}; border-radius: 6px; background-color: {bg}; padding: 3px; }}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(5, 4, 5, 4)
            cl.setSpacing(2)

            chevron = "▾" if is_expanded else "▸"
            dot = "●" if is_active else "○"
            row_btn = QPushButton(f"{chevron} {dot} {fault['name']} ({fault['osi']})")
            row_btn.setStyleSheet("text-align:left;border:none;background:transparent;font-weight:bold;padding:2px;")
            row_btn.clicked.connect(lambda _c=False, fc=code: self._toggle_accordion(fc))
            cl.addWidget(row_btn)

            if is_expanded:
                for idx, step in enumerate(fault["steps"]):
                    is_live_step = self.canvas._ctrl_up and is_active and (idx == wf_step % len(fault["steps"]))
                    prefix = "▶ " if is_live_step else "   "
                    sl = QLabel(f"{prefix}{step}")
                    sl.setWordWrap(True)
                    sl.setFont(QFont("Noto Sans", 7, QFont.Weight.Bold if is_live_step else QFont.Weight.Normal))
                    if is_live_step:
                        sl.setStyleSheet("color:#dc2626;" if not self._dark else "color:#fca5a5;")
                    cl.addWidget(sl)

                act_btn = QPushButton("✓ Heal Fault" if is_active else "⚡ Inject Fault")
                act_btn.setEnabled(self.canvas._ctrl_up)
                if self.canvas._ctrl_up:
                    act_btn.setStyleSheet(
                        f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:4px;border-radius:4px;"
                    )
                act_btn.clicked.connect(lambda _c=False, fc=code: self._on_toggle_fault(fc))
                cl.addWidget(act_btn)

            self.fault_list_layout.addWidget(card)

    def _update_osi_bar(self) -> None:
        names = {1: "PHYSICAL", 2: "DATA LINK", 3: "NETWORK", 4: "TRANSPORT", 5: "SESSION", 6: "PRESENTATION", 7: "APPLICATION"}
        target_code = next(iter(self._active_faults), self._selected_code)
        osi_num = FAULT_BY_CODE.get(target_code, FAULTS[0])["osi_num"]
        is_fault = bool(self._active_faults)
        self.osi_name_lbl.setText(names.get(osi_num, ""))
        self.osi_name_lbl.setStyleSheet(f"color:{'#dc2626' if is_fault else ('#38bdf8' if self._dark else '#1d4ed8')};font-weight:bold;")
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
        if self.canvas._ctrl_up:
            self.inject_sel_btn.setStyleSheet(
                f"background-color:{'#059669' if is_active else '#dc2626'};color:white;border:none;padding:7px;border-radius:6px;font-weight:bold;"
            )
        else:
            self.inject_sel_btn.setStyleSheet("")
        self._update_osi_bar()

    def _on_anim_tick(self) -> None:
        step = self.canvas.tick()
        if step != self._last_wf_step:
            self._last_wf_step = step
            if self.canvas._ctrl_up and self._active_faults and self._expanded_code in self._active_faults:
                self._rebuild_fault_list()

    def _append_log(self, text: str) -> None:
        self.log_view.append(text)

    def _push_packet_row(self, src: str, dst: str, proto: str, info: str) -> None:
        if not self._playing:
            return
        self._packet_seq += 1
        t = datetime.now().strftime("%H:%M:%S")
        self._packet_rows.appendleft((str(self._packet_seq), t, src, dst, proto, info))
        self.pkt_table.setRowCount(len(self._packet_rows))
        for r_idx, row in enumerate(self._packet_rows):
            for c_idx, val in enumerate(row):
                self.pkt_table.setItem(r_idx, c_idx, QTableWidgetItem(val))

    def _run_async(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _elevated_command(self) -> list[str] | None:
        """Prefer cached sudo or native KDE kdialog -> sudo -S, fallback to pkexec."""
        if subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False).returncode == 0:
            return ["sudo", "-n", "bash", str(self._root / "scripts" / "start_controller_root.sh")]
        if shutil.which("kdialog"):
            pw = subprocess.run(
                ["kdialog", "--title", "System 2 Authentication", "--password", "Enter sudo password to configure router & start port 9100:"],
                capture_output=True,
                text=True,
                check=False,
            )
            if pw.returncode != 0 or not pw.stdout.strip():
                return None
            self._pending_sudo_pw = pw.stdout.strip() + "\n"
            return ["sudo", "-S", "-p", "", "bash", str(self._root / "scripts" / "start_controller_root.sh")]
        self._pending_sudo_pw = ""
        return ["pkexec", "bash", str(self._root / "scripts" / "start_controller_root.sh")]

    def _on_start_clicked(self) -> None:
        self.start_btn.setEnabled(False)
        self.log_signal.emit(f"[START] Configuring static IP {self._ctrl_ip} and starting Error Controller...")

        def worker() -> None:
            self._pending_sudo_pw = ""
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

                cmd = self._elevated_command()
                if cmd is None:
                    self.log_signal.emit("[CANCELLED] Password entry cancelled.")
                    return

                self.log_signal.emit("[LAUNCH] Starting router setup & FastAPI server (:9100 / :8080)...")
                self._server_proc = subprocess.Popen(
                    cmd,
                    cwd=str(self._root),
                    stdin=subprocess.PIPE if self._pending_sudo_pw else None,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                if self._pending_sudo_pw and self._server_proc.stdin is not None:
                    self._server_proc.stdin.write(self._pending_sudo_pw)
                    self._server_proc.stdin.flush()
                    self._server_proc.stdin.close()
                self._pending_sudo_pw = ""

                assert self._server_proc.stdout is not None
                for line in self._server_proc.stdout:
                    clean = line.rstrip()
                    if clean:
                        self.log_signal.emit(clean)
            except Exception as exc:
                self.log_signal.emit(f"[ERROR] Failed to start controller: {exc}")
            finally:
                self._pending_sudo_pw = ""
                if not self.canvas._ctrl_up:
                    self.start_btn.setEnabled(True)

        self._run_async(worker)

    def _on_stop_clicked(self) -> None:
        self.log_signal.emit("[STOP] Resetting all faults, stopping server, and restoring Wi-Fi DHCP...")

        def worker() -> None:
            try:
                self._api.shutdown()
                self.log_signal.emit("[OK] Server shut down cleanly and faults cleared.")
            except Exception as exc:
                self.log_signal.emit(f"[INFO] Shutdown note: {exc}")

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
            def check_ctrl():
                try:
                    return self._api.health()
                except Exception:
                    return None

            def check_brain() -> bool:
                try:
                    self._api.get_url_json(f"http://{self._brain_ip}:8000/api/state", timeout=0.5)
                    return True
                except Exception:
                    return False

            def check_edge():
                try:
                    return self._api.get_url_json(f"http://{self._edge_ip}:9100/health", timeout=0.5)
                except Exception:
                    return None

            with ThreadPoolExecutor(max_workers=3) as pool:
                f_c = pool.submit(check_ctrl)
                f_b = pool.submit(check_brain)
                f_e = pool.submit(check_edge)
                snap: dict[str, Any] = {
                    "ctrl": f_c.result(),
                    "brain_up": f_b.result(),
                    "edge": f_e.result(),
                }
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
        self._update_button_states(ctrl_up)

        if active != prev_faults or ctrl_up != prev_ctrl:
            for added in sorted(active - prev_faults):
                self._push_packet_row(self._ctrl_ip, self._edge_ip, "FAULT", f"Injected {added}")
                self._expanded_code = added
                self._selected_code = added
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
