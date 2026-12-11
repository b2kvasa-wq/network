"""Live OS and network telemetry collector for System 2."""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import psutil

from src.fault_engine import FaultEngine
from src.settings import Settings
from src.telecom_service import TelecomService

CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]

_MTU_RE = re.compile(r"\bmtu\s+(\d+)\b")
_STATE_RE = re.compile(r"\bstate\s+(\S+)\b")


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


class TelemetryCollector:
    """Object-oriented OS and interface telemetry reader for System 2."""

    def __init__(
        self,
        settings: Settings,
        fault_engine: FaultEngine,
        telecom_service: TelecomService,
        runner: CommandRunner | None = None,
        ip_forward_proc: Path = Path("/proc/sys/net/ipv4/ip_forward"),
    ) -> None:
        self._settings = settings
        self._fault_engine = fault_engine
        self._telecom_service = telecom_service
        self._runner = runner or _default_runner
        self._ip_forward_proc = ip_forward_proc

    def read_ip_link(self, iface: str) -> tuple[int | None, str]:
        try:
            proc = self._runner(["ip", "link", "show", "dev", iface])
        except OSError:
            return None, "ERROR"
        if proc.returncode != 0:
            return None, "MISSING"
        mtu_match = _MTU_RE.search(proc.stdout)
        state_match = _STATE_RE.search(proc.stdout)
        mtu = int(mtu_match.group(1)) if mtu_match else None
        state = state_match.group(1) if state_match else "UNKNOWN"
        return mtu, state

    def read_ip_forward(self) -> int | None:
        try:
            return int(self._ip_forward_proc.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def read_tc_qdisc(self, iface: str) -> str:
        try:
            proc = self._runner(["tc", "qdisc", "show", "dev", iface])
        except OSError:
            return "unavailable"
        if proc.returncode != 0:
            return (proc.stderr or "unavailable").strip()
        return proc.stdout.strip() or "none"

    def collect(self) -> dict[str, Any]:
        """Collect live OS network state, active faults, and host resource telemetry."""
        s = self._settings
        wifi_mtu, wifi_state = self.read_ip_link(s.WIFI_IFACE)
        _, dummy_state = self.read_ip_link(s.DUMMY_IFACE)
        ip_forward = self.read_ip_forward()
        tc_qdisc = self.read_tc_qdisc(s.WIFI_IFACE)
        active_faults = self._fault_engine.active_faults
        telecom_port_up = self._telecom_service.is_running()
        dhcp_pool_free = self._fault_engine.dhcp_pool_free

        healthy = (
            len(active_faults) == 0
            and ip_forward == 1
            and telecom_port_up
            and (wifi_mtu is None or wifi_mtu >= 1500)
        )

        return {
            "status": "ok",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "node_name": s.NODE_NAME,
            "node_role": s.NODE_ROLE,
            "controller_ip": s.CONTROLLER_IP,
            "brain_ip": s.BRAIN_IP,
            "edge_ip": s.EDGE_IP,
            "control_port": s.CONTROL_PORT,
            "telecom_port": s.TELECOM_PORT,
            "wifi_iface": s.WIFI_IFACE,
            "wifi_state": wifi_state,
            "wifi_mtu": wifi_mtu,
            "dummy_iface": s.DUMMY_IFACE,
            "dummy_state": dummy_state,
            "ip_forward": ip_forward,
            "tc_qdisc": tc_qdisc,
            "telecom_port_up": telecom_port_up,
            "dhcp_pool_free": dhcp_pool_free,
            "cpu_percent": psutil.cpu_percent(interval=None),
            "memory_percent": psutil.virtual_memory().percent,
            "active_faults": active_faults,
            "healthy": healthy,
        }


def collect_telemetry(
    settings: Settings,
    fault_engine: FaultEngine,
    telecom_service: TelecomService,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Functional helper preserving compatibility for direct callers."""
    return TelemetryCollector(settings, fault_engine, telecom_service, runner=runner).collect()
