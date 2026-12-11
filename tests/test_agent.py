"""Automated tests for error-controller-pc2 modules and FastAPI endpoints."""

from __future__ import annotations

import socket
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from src.agent_server import create_app
from src.fault_engine import FAULT_CATALOG, FaultEngine
from src.settings import Settings, load_settings
from src.telecom_service import TelecomService


def _make_test_settings(tmp_path: Path) -> Settings:
    base = load_settings()
    return Settings(
        NODE_NAME=base.NODE_NAME,
        NODE_ROLE=base.NODE_ROLE,
        WIFI_IFACE=base.WIFI_IFACE,
        DUMMY_IFACE=base.DUMMY_IFACE,
        BRAIN_IP=base.BRAIN_IP,
        CONTROLLER_IP=base.CONTROLLER_IP,
        EDGE_IP=base.EDGE_IP,
        CONTROL_PORT=base.CONTROL_PORT,
        TELECOM_PORT=0,
        PROJECT_ROOT=base.PROJECT_ROOT,
        LOG_FILE=tmp_path / "fault_audit.log",
    )


class FakeCommandRunner:
    """Captures OS commands cleanly without requiring root privileges in tests."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.iptables_rules: set[tuple[str, ...]] = set()
        self.mtu: int = 1500
        self.dummy_state: str = "UP"

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(cmd)
        if cmd[:3] == ["iptables", "-C", "FORWARD"]:
            rule = tuple(cmd[3:])
            rc = 0 if rule in self.iptables_rules else 1
            return subprocess.CompletedProcess(cmd, rc, "", "")
        if cmd[:4] == ["iptables", "-I", "FORWARD", "1"]:
            rule = tuple(cmd[4:])
            self.iptables_rules.add(rule)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["iptables", "-D", "FORWARD"]:
            rule = tuple(cmd[3:])
            self.iptables_rules.discard(rule)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["ip", "link", "set"] and "mtu" in cmd:
            self.mtu = int(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["ip", "link", "set"] and cmd[-1] in ("up", "down"):
            self.dummy_state = cmd[-1].upper()
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["ip", "link", "show"]:
            iface = cmd[-1]
            if iface == "telecom0":
                return subprocess.CompletedProcess(
                    cmd, 0, f"9: telecom0: <BROADCAST> mtu 1500 state {self.dummy_state}", ""
                )
            return subprocess.CompletedProcess(
                cmd, 0, f"3: {iface}: <BROADCAST,MULTICAST,UP> mtu {self.mtu} state UP", ""
            )
        if cmd[:3] == ["tc", "qdisc", "show"]:
            return subprocess.CompletedProcess(cmd, 0, "qdisc noqueue 0: root refcnt 2", "")
        if cmd == ["ip", "route"]:
            return subprocess.CompletedProcess(cmd, 0, "default via 192.168.1.1 dev wlan0", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_telecom_service_responds_and_stops() -> None:
    # Bind ephemeral port 0 so test never collides with a running instance
    worker = TelecomService(host="127.0.0.1", port=0)
    assert worker.start() is True
    assert worker.is_running() is True
    bound_port = worker._server.server_address[1]  # type: ignore[union-attr]

    with socket.create_connection(("127.0.0.1", bound_port), timeout=2.0) as sock:
        data = sock.recv(1024)
        assert data == b"TELECOM-NODE-OK\n"

    assert worker.stop() is True
    assert worker.is_running() is False


def test_all_9_faults_inject_heal_and_reset(tmp_path: Path) -> None:
    settings = _make_test_settings(tmp_path)
    runner = FakeCommandRunner()
    worker = TelecomService(host="127.0.0.1", port=0)
    engine = FaultEngine(settings, worker, command_runner=runner, register_signals=False)
    app = create_app(
        settings=settings,
        telecom_service=worker,
        fault_engine=engine,
        command_runner=runner,
        register_signals=False,
    )

    with TestClient(app) as client:
        faults_resp = client.get("/faults")
        assert faults_resp.status_code == 200
        faults = faults_resp.json()["faults"]
        assert len(faults) == 9

        for spec in FAULT_CATALOG:
            inj = client.post(f"/inject/{spec.code}")
            assert inj.status_code == 200
            assert inj.json()["fault_code"] == spec.code
            assert spec.code in inj.json()["telemetry"]["active_faults"]

            heal = client.post(f"/heal/{spec.code}")
            assert heal.status_code == 200
            assert spec.code not in heal.json()["telemetry"]["active_faults"]

        # Verify MTU and DHCP state changes and /reset recovery
        client.post("/inject/CFG-MTU-MISMATCH-010")
        client.post("/inject/DHCP-EXHAUST-006")
        health = client.get("/health").json()
        assert health["wifi_mtu"] == 900
        assert health["dhcp_pool_free"] == 0

        reset_resp = client.post("/reset")
        assert reset_resp.status_code == 200
        reset_telemetry = reset_resp.json()["telemetry"]
        assert reset_telemetry["active_faults"] == []
        assert reset_telemetry["wifi_mtu"] == 1500
        assert reset_telemetry["dhcp_pool_free"] == 50


def test_cli_whitelist_and_fix_commands(tmp_path: Path) -> None:
    settings = _make_test_settings(tmp_path)
    runner = FakeCommandRunner()
    worker = TelecomService(host="127.0.0.1", port=0)
    engine = FaultEngine(settings, worker, command_runner=runner, register_signals=False)
    app = create_app(
        settings=settings,
        telecom_service=worker,
        fault_engine=engine,
        command_runner=runner,
        register_signals=False,
    )

    with TestClient(app) as client:
        for cmd in ("show interface", "show mtu", "show route", "show tc", "show faults"):
            resp = client.post("/cli", json={"command": cmd})
            assert resp.status_code == 200
            assert resp.json()["ok"] is True

        client.post("/inject/CFG-MTU-MISMATCH-010")
        fix_resp = client.post("/cli", json={"command": "fix cfg-mtu-mismatch-010"})
        assert fix_resp.status_code == 200
        assert engine.active_faults == []

        rejected = client.post("/cli", json={"command": "rm -rf /"})
        assert rejected.status_code == 400
