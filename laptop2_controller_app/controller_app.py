"""OOP PyQt6 Desktop App for Laptop 2 (Error Controller PC 2)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QFont
from PyQt6.QtWidgets import (
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "http://127.0.0.1:9100"

FAULTS: tuple[tuple[str, str, str], ...] = (
    ("LINK-DOWN-001", "1. Link Failure", "Layer 1/2"),
    ("PKT-DROP-002", "2. Packet Loss (35%)", "Layer 2"),
    ("LAT-HIGH-003", "3. High Latency (450ms)", "Layer 3/4"),
    ("CONG-Q-004", "4. Congestion (256kbit)", "Layer 2/3"),
    ("DNS-TIMEOUT-005", "5. DNS Timeout (Port 53)", "Layer 7"),
    ("DHCP-EXHAUST-006", "6. DHCP Exhaust (67/68)", "Layer 7"),
    ("BGP-ROUTE-FLAP-007", "7. Route Flap (ip_fwd=0)", "Layer 3"),
    ("IF-ADMIN-DOWN-009", "8. Admin Down (telecom0)", "Layer 1/2"),
    ("CFG-MTU-MISMATCH-010", "9. MTU Mismatch (900)", "Layer 2/3"),
)


class ControllerApiClient:
    """Durable HTTP client for communicating with the local Error Controller agent."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        self._base_url = base_url.rstrip("/")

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


class ErrorControllerWindow(QMainWindow):
    """Main desktop GUI managing System 2 startup, fault injection, and DHCP recovery."""

    log_signal = pyqtSignal(str)
    status_signal = pyqtSignal(str, bool)

    def __init__(self, project_root: Path = PROJECT_ROOT) -> None:
        super().__init__()
        self._root = project_root
        self._api = ControllerApiClient()
        self._server_proc: subprocess.Popen[str] | None = None
        self._active_faults: set[str] = set()
        self._fault_buttons: dict[str, QPushButton] = {}

        self.setWindowTitle("System 2 — Error Controller PC 2 (Desktop App)")
        self.resize(860, 650)
        self._build_ui()

        self.log_signal.connect(self._append_log)
        self.status_signal.connect(self._set_status_banner)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._refresh_telemetry)
        self._poll_timer.start()
        self._refresh_telemetry()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget { background-color: #0b1120; color: #e2e8f0; font-family: 'Noto Sans', sans-serif; }
            QGroupBox { border: 1px solid #233252; border-radius: 8px; margin-top: 10px; padding-top: 14px; font-weight: bold; color: #38bdf8; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; }
            QPushButton { background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 10px 14px; font-weight: bold; color: #e2e8f0; }
            QPushButton:hover { background-color: #334155; }
            QPushButton:disabled { opacity: 0.45; }
            QTextEdit { background-color: #070b14; border: 1px solid #1e293b; border-radius: 8px; color: #a7f3d0; font-family: monospace; font-size: 12px; }
            """
        )

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(12)

        header = QLabel("SYSTEM 2: ERROR CONTROLLER PC 2 (KUBUNTU TRANSIT ROUTER)")
        header.setFont(QFont("Noto Sans", 14, QFont.Weight.Bold))
        header.setStyleSheet("color: #38bdf8;")
        layout.addWidget(header)

        self.status_label = QLabel("STATUS: STOPPED (Click START to configure 192.168.1.20 & launch)")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet(
            "background-color: #1e293b; border: 1px solid #475569; border-radius: 8px; padding: 10px; font-weight: bold;"
        )
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("▶  START ERROR CONTROLLER")
        self.start_btn.setStyleSheet("background-color: #059669; border: none; color: white; font-size: 14px; padding: 14px;")
        self.start_btn.clicked.connect(self._on_start_clicked)
        btn_row.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹  STOP & RESTORE WIFI (DHCP)")
        self.stop_btn.setStyleSheet("background-color: #dc2626; border: none; color: white; font-size: 14px; padding: 14px;")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        btn_row.addWidget(self.stop_btn)

        self.reset_btn = QPushButton("↺  Reset All Faults")
        self.reset_btn.setStyleSheet("background-color: #d97706; border: none; color: white; font-size: 13px; padding: 14px;")
        self.reset_btn.clicked.connect(self._on_reset_faults)
        btn_row.addWidget(self.reset_btn)
        layout.addLayout(btn_row)

        telem_box = QGroupBox("Live Kernel & Network Telemetry")
        telem_layout = QHBoxLayout(telem_box)
        self.telem_label = QLabel("IP: -- | ip_forward: -- | Wi-Fi MTU: -- | telecom0: -- | Port 8080: -- | Active Faults: NONE")
        self.telem_label.setStyleSheet("color: #cbd5e1; font-family: monospace; font-size: 12px;")
        telem_layout.addWidget(self.telem_label)
        layout.addWidget(telem_box)

        faults_box = QGroupBox("Real-Time Fault Injector (Click Any Error to Inject / Click Again to Heal)")
        grid = QGridLayout(faults_box)
        for idx, (code, label, layer) in enumerate(FAULTS):
            btn = QPushButton(f"{label}\n[{code} | {layer}]")
            btn.setMinimumHeight(56)
            btn.clicked.connect(lambda _checked=False, c=code: self._on_toggle_fault(c))
            self._fault_buttons[code] = btn
            grid.addWidget(btn, idx // 3, idx % 3)
        layout.addWidget(faults_box)

        log_box = QGroupBox("Controller Setup & Fault Activity Log")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        log_layout.addWidget(self.log_view)
        layout.addWidget(log_box)

    def _append_log(self, text: str) -> None:
        self.log_view.append(text)

    def _set_status_banner(self, text: str, running: bool) -> None:
        self.status_label.setText(text)
        if running:
            self.status_label.setStyleSheet(
                "background-color: #064e3b; border: 1px solid #10b981; color: #a7f3d0; border-radius: 8px; padding: 10px; font-weight: bold;"
            )
        else:
            self.status_label.setStyleSheet(
                "background-color: #1e293b; border: 1px solid #475569; color: #e2e8f0; border-radius: 8px; padding: 10px; font-weight: bold;"
            )

    def _run_async(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _on_start_clicked(self) -> None:
        self.start_btn.setEnabled(False)
        self.log_signal.emit("[START] Applying static IP 192.168.1.20 and starting Error Controller...")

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
                    self.status_signal.emit("STATUS: RUNNING on 192.168.1.20:9100 (Ready for Brain & Edge)", True)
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
            self.status_signal.emit("STATUS: STOPPED & DHCP RESTORED", False)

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

    def _refresh_telemetry(self) -> None:
        try:
            data = self._api.health()
        except Exception:
            self._active_faults = set()
            self._update_fault_button_styles(False)
            if not self.start_btn.isEnabled():
                return
            self._set_status_banner("STATUS: STOPPED (Click START to configure 192.168.1.20 & launch)", False)
            return

        active = set(data.get("active_faults") or [])
        self._active_faults = active
        self._update_fault_button_styles(True)

        if active:
            self._set_status_banner(f"STATUS: RUNNING — ACTIVE FAULT(S): {', '.join(sorted(active))}", True)
        else:
            self._set_status_banner("STATUS: RUNNING & HEALTHY on 192.168.1.20:9100", True)

        self.telem_label.setText(
            f"IP: {data.get('controller_ip')} | "
            f"ip_forward: {data.get('ip_forward')} | "
            f"Wi-Fi MTU: {data.get('wifi_mtu')} | "
            f"telecom0: {data.get('dummy_state')} | "
            f"Port 8080: {'UP' if data.get('telecom_port_up') else 'DOWN'} | "
            f"DHCP Free: {data.get('dhcp_pool_free')}"
        )

    def _update_fault_button_styles(self, server_up: bool) -> None:
        for code, btn in self._fault_buttons.items():
            btn.setEnabled(server_up)
            if not server_up:
                btn.setStyleSheet("")
            elif code in self._active_faults:
                btn.setStyleSheet("background-color: #991b1b; border: 2px solid #f87171; color: #fff;")
            else:
                btn.setStyleSheet("background-color: #13203b; border: 1px solid #10b981; color: #e2e8f0;")

    def closeEvent(self, event: QCloseEvent) -> None:
        try:
            self._api.shutdown()
        except Exception:
            pass
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    win = ErrorControllerWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
