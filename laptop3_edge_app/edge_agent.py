"""System 3: OOP Edge Target (Cell Tower #402 / Subscriber Node) on Windows."""

from __future__ import annotations

import os
import platform
import re
import socket
import socketserver
import subprocess
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


@dataclass(frozen=True)
class EdgeConfig:
    """Typed runtime configuration for System 3 (Edge Target)."""

    brain_ip: str
    controller_ip: str
    edge_ip: str
    control_port: int
    telecom_port: int
    dns_port: int

    @classmethod
    def load(cls, env_path: Path | None = None) -> "EdgeConfig":
        target = env_path or (Path(__file__).resolve().parent / "config.env")
        values: dict[str, str] = {}
        if target.exists():
            for raw in target.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()

        def get(key: str, default: str) -> str:
            return os.environ.get(key) or values.get(key) or default

        return cls(
            brain_ip=get("BRAIN_IP", "192.168.1.10"),
            controller_ip=get("CONTROLLER_IP", "192.168.1.20"),
            edge_ip=get("EDGE_IP", "192.168.1.30"),
            control_port=int(get("CONTROL_PORT", "9100")),
            telecom_port=int(get("TELECOM_PORT", "8080")),
            dns_port=int(get("DNS_PORT", "53")),
        )


def parse_ping_output(stdout: str, returncode: int) -> tuple[float | None, float]:
    """Parse Windows or Linux ping output into (avg_rtt_ms, loss_pct)."""
    loss_win = re.search(r"\((\d+(?:\.\d+)?)%\s+loss\)", stdout, re.IGNORECASE)
    loss_lin = re.search(r"(\d+(?:\.\d+)?)%\s+packet\s+loss", stdout, re.IGNORECASE)
    if loss_win:
        loss_pct = float(loss_win.group(1))
    elif loss_lin:
        loss_pct = float(loss_lin.group(1))
    else:
        loss_pct = 0.0 if returncode == 0 else 100.0

    rtt_win = re.search(r"Average\s*=\s*(\d+(?:\.\d+)?)\s*ms", stdout, re.IGNORECASE)
    rtt_lin = re.search(r"rtt\s+min/avg/max/mdev\s*=\s*[\d.]+/([\d.]+)/", stdout, re.IGNORECASE)
    if rtt_win:
        rtt_ms = float(rtt_win.group(1))
    elif rtt_lin:
        rtt_ms = float(rtt_lin.group(1))
    else:
        rtt_ms = None
    return rtt_ms, loss_pct


def classify_edge_state(rtt_ms: float | None, loss_pct: float) -> tuple[str, str]:
    """Classify downstream edge link health and alarm code."""
    if loss_pct >= 100.0:
        return "DOWN", "EDGE-UPSTREAM-TIMEOUT"
    if loss_pct >= 15.0:
        return "DEGRADED", "EDGE-PKT-LOSS"
    if rtt_ms is not None and rtt_ms >= 250.0:
        return "SLOW", "EDGE-HIGH-LATENCY"
    return "UP", "NONE"


class _ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _ReusableUDPServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True


class _EdgeTelecomHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            self.request.sendall(b"EDGE-TOWER-402-OK\n")
        except OSError:
            pass


def _make_dns_handler(edge_ip: str):
    class _MiniDNSHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            data, sock = self.request
            if len(data) < 12:
                return
            header = data[:2] + b"\x81\x80" + data[4:6] + b"\x00\x01\x00\x00\x00\x00"
            idx = 12
            while idx < len(data) and data[idx] != 0:
                idx += data[idx] + 1
            question = data[12 : min(idx + 5, len(data))]
            answer = b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + socket.inet_aton(edge_ip)
            try:
                sock.sendto(header + question + answer, self.client_address)
            except OSError:
                pass

    return _MiniDNSHandler


class EdgeServiceManager:
    """Manages lifecycle of Edge TCP (8080) and UDP DNS (53) listeners."""

    def __init__(self, edge_ip: str, telecom_port: int, dns_port: int) -> None:
        self._edge_ip = edge_ip
        self._telecom_port = telecom_port
        self._dns_port = dns_port
        self._tcp_server: _ReusableTCPServer | None = None
        self._dns_server: _ReusableUDPServer | None = None
        self.telecom_port_up = False
        self.dns_port_up = False

    def start(self) -> None:
        try:
            self._tcp_server = _ReusableTCPServer(("0.0.0.0", self._telecom_port), _EdgeTelecomHandler)
            threading.Thread(target=self._tcp_server.serve_forever, daemon=True).start()
            self.telecom_port_up = True
        except OSError:
            self._tcp_server = None
            self.telecom_port_up = False

        if self._dns_port > 0:
            try:
                self._dns_server = _ReusableUDPServer(("0.0.0.0", self._dns_port), _make_dns_handler(self._edge_ip))
                threading.Thread(target=self._dns_server.serve_forever, daemon=True).start()
                self.dns_port_up = True
            except OSError:
                self._dns_server = None
                self.dns_port_up = False

    def stop(self) -> None:
        if self._tcp_server is not None:
            self._tcp_server.shutdown()
            self._tcp_server.server_close()
            self._tcp_server = None
            self.telecom_port_up = False
        if self._dns_server is not None:
            self._dns_server.shutdown()
            self._dns_server.server_close()
            self._dns_server = None
            self.dns_port_up = False


class EdgeProbeMonitor:
    """Continuously probes Controller + Brain in parallel to capture live interlink & faults."""

    def __init__(
        self,
        brain_ip: str,
        controller_ip: str = "192.168.1.20",
        control_port: int = 9100,
        brain_port: int = 8000,
        interval_sec: float = 1.2,
    ) -> None:
        self._brain_ip = brain_ip
        self._controller_ip = controller_ip
        self._control_port = control_port
        self._brain_port = brain_port
        self._interval = interval_sec
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="edge-probe")
        self._state: dict[str, Any] = {
            "upstream_rtt_ms": None,
            "upstream_loss_pct": 0.0,
            "upstream_status": "INITIALIZING",
            "edge_alarm": "NONE",
            "controller_reachable": False,
            "brain_reachable": False,
            "last_probe_utc": None,
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="edge-probe", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._executor.shutdown(wait=False)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _ping_once(self) -> tuple[float | None, float]:
        is_win = platform.system().lower().startswith("win")
        cmd = ["ping", "-n", "3", "-w", "750", self._brain_ip] if is_win else ["ping", "-c", "3", "-W", "1", self._brain_ip]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
            return parse_ping_output(proc.stdout or "", proc.returncode)
        except (OSError, subprocess.SubprocessError):
            return None, 100.0

    @staticmethod
    def _http_up(url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=0.6) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            f_ping = self._executor.submit(self._ping_once)
            f_ctrl = self._executor.submit(self._http_up, f"http://{self._controller_ip}:{self._control_port}/health")
            f_brain = self._executor.submit(self._http_up, f"http://{self._brain_ip}:{self._brain_port}/api/state")
            rtt_ms, loss_pct = f_ping.result()
            ctrl_up = f_ctrl.result()
            brain_up = f_brain.result()
            status, alarm = classify_edge_state(rtt_ms, loss_pct)
            with self._lock:
                self._state.update(
                    {
                        "upstream_rtt_ms": rtt_ms,
                        "upstream_loss_pct": loss_pct,
                        "upstream_status": status,
                        "edge_alarm": alarm,
                        "controller_reachable": ctrl_up,
                        "brain_reachable": brain_up,
                        "last_probe_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                )
            self._stop.wait(self._interval)


class EdgeAgentServer:
    """Assembles System 3 services, background probe, and FastAPI endpoints."""

    def __init__(
        self,
        config: EdgeConfig | None = None,
        telecom_port: int | None = None,
        dns_port: int | None = None,
        enable_background_probe: bool = True,
    ) -> None:
        self.cfg = config or EdgeConfig.load()
        t_port = self.cfg.telecom_port if telecom_port is None else telecom_port
        d_port = self.cfg.dns_port if dns_port is None else dns_port
        self.services = EdgeServiceManager(self.cfg.edge_ip, t_port, d_port)
        self.monitor = EdgeProbeMonitor(
            self.cfg.brain_ip,
            controller_ip=self.cfg.controller_ip,
            control_port=self.cfg.control_port,
        )
        self._enable_probe = enable_background_probe
        self._t_port = t_port

    def build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(_: FastAPI):
            self.services.start()
            if self._enable_probe:
                self.monitor.start()
            try:
                yield
            finally:
                self.monitor.stop()
                self.services.stop()

        application = FastAPI(title="Edge Target PC 3 Agent", version="1.1.0", lifespan=lifespan)
        application.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

        @application.get("/health")
        @application.get("/metrics")
        def get_health() -> dict[str, Any]:
            return {
                "status": "ok",
                "node_name": "edge-target-pc3",
                "node_role": "EdgeRouter-D / Tower-402",
                "edge_ip": self.cfg.edge_ip,
                "controller_ip": self.cfg.controller_ip,
                "brain_ip": self.cfg.brain_ip,
                "telecom_port": self._t_port,
                "telecom_port_up": self.services.telecom_port_up,
                "dns_port_up": self.services.dns_port_up,
                "cpu_percent": psutil.cpu_percent(interval=None),
                "memory_percent": psutil.virtual_memory().percent,
                **self.monitor.snapshot(),
            }

        return application


def create_app(
    telecom_port: int | None = None,
    dns_port: int | None = None,
    enable_background_probe: bool = True,
) -> FastAPI:
    return EdgeAgentServer(
        telecom_port=telecom_port,
        dns_port=dns_port,
        enable_background_probe=enable_background_probe,
    ).build_app()


app = create_app()
