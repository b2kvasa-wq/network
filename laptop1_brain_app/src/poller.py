"""Fast parallel 2-second multi-layer network poller for System 1 (Brain)."""

from __future__ import annotations

import platform
import re
import socket
import subprocess
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import requests

from src.config import BrainSettings, X733_METADATA
from src.correlator import AlarmCorrelationEngine
from src.database import NOCDatabase
from src.rag_engine import HybridRAGEngine


class WireProbeRunner:
    """Executes parallel ICMP, DF-MTU, TCP, UDP-DNS, and HTTP health probes."""

    def __init__(self, settings: BrainSettings) -> None:
        self._s = settings
        self._is_win = platform.system().lower().startswith("win")
        self._session = requests.Session()
        self._executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="wire-probe")

    def close(self) -> None:
        self._executor.shutdown(wait=False)
        self._session.close()

    @staticmethod
    def _parse_ping(stdout: str, rc: int) -> tuple[float | None, float]:
        loss_win = re.search(r"\((\d+(?:\.\d+)?)%\s+loss\)", stdout, re.IGNORECASE)
        loss_lin = re.search(r"(\d+(?:\.\d+)?)%\s+packet\s+loss", stdout, re.IGNORECASE)
        if loss_win:
            loss_pct = float(loss_win.group(1))
        elif loss_lin:
            loss_pct = float(loss_lin.group(1))
        else:
            loss_pct = 0.0 if rc == 0 else 100.0

        rtt_win = re.search(r"Average\s*=\s*(\d+(?:\.\d+)?)\s*ms", stdout, re.IGNORECASE)
        rtt_lin = re.search(r"rtt\s+min/avg/max/mdev\s*=\s*[\d.]+/([\d.]+)/", stdout, re.IGNORECASE)
        if rtt_win:
            rtt_ms = float(rtt_win.group(1))
        elif rtt_lin:
            rtt_ms = float(rtt_lin.group(1))
        else:
            rtt_ms = None
        return rtt_ms, loss_pct

    def _ping_host(self, ip: str) -> tuple[bool, float | None, float]:
        cmd = ["ping", "-n", "3", "-w", "750", ip] if self._is_win else ["ping", "-c", "3", "-W", "1", ip]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
            rtt, loss = self._parse_ping(proc.stdout or "", proc.returncode)
            return loss < 100.0, rtt, loss
        except (OSError, subprocess.SubprocessError):
            return False, None, 100.0

    def _probe_df_mtu(self, ip: str) -> bool:
        cmd = (
            ["ping", "-n", "1", "-f", "-l", "1472", "-w", "800", ip]
            if self._is_win
            else ["ping", "-c", "1", "-M", "do", "-s", "1472", "-W", "1", ip]
        )
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _probe_tcp_port(ip: str, port: int) -> bool:
        try:
            with socket.create_connection((ip, port), timeout=1.0):
                return True
        except OSError:
            return False

    @staticmethod
    def _probe_udp_dns(ip: str, port: int) -> bool:
        qname = b"\x07tower01\x07telecom\x05local\x00"
        packet = b"\xaa\xbb\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + qname + b"\x00\x01\x00\x01"
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(1.0)
                sock.sendto(packet, (ip, port))
                resp, _ = sock.recvfrom(512)
                return len(resp) >= 12 and resp[:2] == b"\xaa\xbb"
        except OSError:
            return False

    def _fetch_json(self, url: str) -> dict[str, Any] | None:
        try:
            resp = self._session.get(url, timeout=0.8)
            return resp.json() if resp.ok else None
        except requests.RequestException:
            return None

    def run_all(self) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        s = self._s
        f_ctrl_h = self._executor.submit(self._fetch_json, f"http://{s.CONTROLLER_IP}:{s.CONTROL_PORT}/health")
        f_edge_h = self._executor.submit(self._fetch_json, f"http://{s.EDGE_IP}:{s.CONTROL_PORT}/health")
        f_ctrl_p = self._executor.submit(self._ping_host, s.CONTROLLER_IP)
        f_edge_p = self._executor.submit(self._ping_host, s.EDGE_IP)
        f_df = self._executor.submit(self._probe_df_mtu, s.EDGE_IP)
        f_c_tcp = self._executor.submit(self._probe_tcp_port, s.CONTROLLER_IP, s.TELECOM_PORT)
        f_e_tcp = self._executor.submit(self._probe_tcp_port, s.EDGE_IP, s.TELECOM_PORT)

        ctrl_health = f_ctrl_h.result()
        edge_health = f_edge_h.result()
        ctrl_icmp_ok, ctrl_rtt_ms, ctrl_loss_pct = f_ctrl_p.result()
        edge_icmp_ok, edge_rtt_ms, edge_loss_pct = f_edge_p.result()
        edge_df_1472_ok = f_df.result() if edge_icmp_ok else False
        ctrl_telecom_ok = f_c_tcp.result()
        edge_telecom_ok = f_e_tcp.result()

        dns_ok = True
        if edge_health and edge_health.get("dns_port_up"):
            dns_ok = self._probe_udp_dns(s.EDGE_IP, s.DNS_PORT)

        probe = {
            "ctrl_agent_ok": ctrl_health is not None,
            "edge_agent_ok": edge_health is not None,
            "ctrl_icmp_ok": ctrl_icmp_ok,
            "ctrl_rtt_ms": ctrl_rtt_ms,
            "ctrl_loss_pct": ctrl_loss_pct,
            "edge_icmp_ok": edge_icmp_ok,
            "edge_rtt_ms": edge_rtt_ms,
            "edge_loss_pct": edge_loss_pct,
            "edge_df_1472_ok": edge_df_1472_ok,
            "ctrl_telecom_ok": ctrl_telecom_ok,
            "edge_telecom_ok": edge_telecom_ok,
            "dns_ok": dns_ok,
        }
        return probe, ctrl_health, edge_health


class NetworkPoller:
    """Continuously polls Controller + Edge Target and drives Correlation + RAG."""

    def __init__(
        self,
        settings: BrainSettings,
        rag: HybridRAGEngine,
        db: NOCDatabase,
        correlator: AlarmCorrelationEngine | None = None,
    ) -> None:
        self._settings = settings
        self._rag = rag
        self._db = db
        self._correlator = correlator or AlarmCorrelationEngine()
        self._prober = WireProbeRunner(settings)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cli_history_context: str = ""
        self._healthy_streak: int = 0
        self._telemetry_history: deque[dict[str, Any]] = deque(maxlen=30)
        self._snapshot: dict[str, Any] = {
            "timestamp": None,
            "probe": {},
            "controller_health": None,
            "edge_health": None,
            "correlation": {"healthy": True, "primary_alarm": None, "secondary_alarms": [], "blast_radius_pct": 0},
            "rag_diagnosis": None,
            "active_ticket": None,
            "history": [],
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="brain-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._prober.close()

    def add_cli_context(self, cli_output: str) -> None:
        with self._lock:
            self._cli_history_context = f"{self._cli_history_context} {cli_output}".strip()[-600:]

    def clear_cli_context(self) -> None:
        with self._lock:
            self._cli_history_context = ""

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._snapshot)

    def poll_once(self) -> dict[str, Any]:
        probe, ctrl_health, edge_health = self._prober.run_all()
        correlation = self._correlator.correlate(probe, ctrl_health, edge_health)
        now_iso = datetime.now(timezone.utc).strftime("%H:%M:%S")

        rag_diag: dict[str, Any] | None = None
        active_ticket: dict[str, Any] | None = None

        if not correlation["healthy"] and correlation["primary_alarm"]:
            self._healthy_streak = 0
            code = correlation["primary_alarm"]
            with self._lock:
                cli_ctx = self._cli_history_context
            symptom = "; ".join(correlation.get("evidence", []))
            rag_diag = self._rag.diagnose(
                alarm_code=code,
                symptom_query=symptom,
                cli_context=cli_ctx,
                source_node=correlation.get("source_node") or "CoreRouter-B (192.168.1.20)",
            )
            meta = X733_METADATA.get(code, {})
            active_ticket = self._db.open_or_get_active_ticket(
                alarm_code=code,
                osi_layer=meta.get("osi_layer", rag_diag["osi_layer"]),
                severity=meta.get("perceivedSeverity", "MAJOR"),
                source_node=rag_diag["source_node"],
                blast_radius_pct=correlation["blast_radius_pct"],
                confidence=rag_diag["confidence"],
                root_cause=rag_diag["root_cause"],
                citations=rag_diag["citations"],
            )
        else:
            self._healthy_streak += 1
            if self._healthy_streak >= 2:
                self._db.resolve_active_tickets(resolution_mode="EXTERNAL_RECOVERY")
                self.clear_cli_context()

        with self._lock:
            self._telemetry_history.append(
                {
                    "time": now_iso,
                    "ctrl_rtt": probe["ctrl_rtt_ms"] if probe["ctrl_rtt_ms"] is not None else 0,
                    "edge_rtt": probe["edge_rtt_ms"] if probe["edge_rtt_ms"] is not None else 0,
                    "edge_loss": probe["edge_loss_pct"],
                }
            )
            self._snapshot = {
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "probe": probe,
                "peers_interlinked": bool(probe.get("ctrl_agent_ok") and probe.get("edge_agent_ok")),
                "controller_health": ctrl_health,
                "edge_health": edge_health,
                "correlation": correlation,
                "rag_diagnosis": rag_diag,
                "active_ticket": active_ticket,
                "history": list(self._telemetry_history),
            }
            return dict(self._snapshot)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            self._stop.wait(self._settings.POLL_INTERVAL_SEC)
