"""FastAPI control server on TCP CONTROL_PORT (9100) for System 2."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.fault_engine import FaultEngine, FaultExecutionError, UnknownFaultError
from src.settings import Settings, load_settings
from src.telecom_service import TelecomService
from src.telemetry import TelemetryCollector

CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


class CliRequest(BaseModel):
    command: str


def _default_cli_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


class WhitelistedCliHandler:
    """Safely executes whitelisted diagnostic and repair NOC CLI commands."""

    _ALLOWED = "show interface | show mtu | show route | show tc | show faults | fix <fault_code> | reset all"

    def __init__(
        self,
        settings: Settings,
        fault_engine: FaultEngine,
        telemetry: TelemetryCollector,
        runner: CommandRunner,
    ) -> None:
        self._settings = settings
        self._fault_engine = fault_engine
        self._telemetry = telemetry
        self._runner = runner
        self._dispatch: dict[str, Callable[[str], dict[str, Any]]] = {
            "show interface": self._show_interface,
            "show mtu": self._show_mtu,
            "show route": self._show_route,
            "show tc": self._show_tc,
            "show faults": self._show_faults,
            "reset all": self._reset_all,
        }

    def execute(self, raw_command: str) -> dict[str, Any]:
        command = " ".join(raw_command.strip().split())
        lower = command.lower()

        handler = self._dispatch.get(lower)
        if handler is not None:
            return handler(command)

        if lower.startswith("fix "):
            return self._fix_fault(command)

        raise HTTPException(status_code=400, detail=f"Command not in whitelist. Allowed: {self._ALLOWED}")

    def _show_interface(self, command: str) -> dict[str, Any]:
        wifi_out = self._runner(["ip", "link", "show", "dev", self._settings.WIFI_IFACE]).stdout.strip()
        dummy_out = self._runner(["ip", "link", "show", "dev", self._settings.DUMMY_IFACE]).stdout.strip()
        output = "\n".join(part for part in (wifi_out, dummy_out) if part) or "No interfaces found."
        return {"ok": True, "command": command, "output": output}

    def _show_mtu(self, command: str) -> dict[str, Any]:
        snap = self._telemetry.collect()
        return {
            "ok": True,
            "command": command,
            "output": f"{self._settings.WIFI_IFACE} mtu={snap['wifi_mtu']} state={snap['wifi_state']}",
        }

    def _show_route(self, command: str) -> dict[str, Any]:
        route_out = self._runner(["ip", "route"]).stdout.strip()
        snap = self._telemetry.collect()
        return {
            "ok": True,
            "command": command,
            "output": f"net.ipv4.ip_forward = {snap['ip_forward']}\n{route_out}",
        }

    def _show_tc(self, command: str) -> dict[str, Any]:
        tc_out = self._runner(["tc", "qdisc", "show", "dev", self._settings.WIFI_IFACE]).stdout.strip()
        return {"ok": True, "command": command, "output": tc_out or "no qdisc rules"}

    def _show_faults(self, command: str) -> dict[str, Any]:
        active = self._fault_engine.active_faults
        return {
            "ok": True,
            "command": command,
            "active_faults": active,
            "output": f"Active faults: {', '.join(active) if active else 'NONE'}",
        }

    def _reset_all(self, command: str) -> dict[str, Any]:
        errors = self._fault_engine.reset_all()
        if errors:
            raise HTTPException(status_code=500, detail=f"Reset errors: {'; '.join(errors)}")
        return {"ok": True, "command": command, "output": "All faults cleared and defaults restored."}

    def _fix_fault(self, command: str) -> dict[str, Any]:
        target_code = command[4:].strip().upper()
        try:
            healed = self._fault_engine.heal(target_code)
        except UnknownFaultError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FaultExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"ok": True, "command": command, "output": f"Healed fault {healed}."}


def create_app(
    settings: Settings | None = None,
    telecom_service: TelecomService | None = None,
    fault_engine: FaultEngine | None = None,
    command_runner: CommandRunner | None = None,
    register_signals: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI control agent application."""
    cfg = settings or load_settings()
    worker = telecom_service or TelecomService(port=cfg.TELECOM_PORT)
    engine = fault_engine or FaultEngine(
        settings=cfg,
        telecom_service=worker,
        command_runner=command_runner,
        register_signals=register_signals,
    )
    runner = command_runner or _default_cli_runner
    telemetry = TelemetryCollector(cfg, engine, worker, runner=runner)
    cli_handler = WhitelistedCliHandler(cfg, engine, telemetry, runner=runner)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        worker.start()
        try:
            yield
        finally:
            engine.reset_all()
            worker.stop()

    application = FastAPI(
        title="Error Controller PC 2 Agent",
        version="1.1.0",
        description="Real-time Linux OS fault injector and out-of-band management server.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health")
    def get_health() -> dict[str, Any]:
        return telemetry.collect()

    @application.get("/faults")
    def get_faults() -> dict[str, Any]:
        return {"node_name": cfg.NODE_NAME, "faults": engine.list_faults()}

    @application.post("/inject/{fault_code}")
    def inject_fault(fault_code: str) -> dict[str, Any]:
        try:
            code = engine.inject(fault_code)
        except UnknownFaultError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FaultExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"status": "injected", "fault_code": code, "telemetry": telemetry.collect()}

    @application.post("/heal/{fault_code}")
    def heal_fault(fault_code: str) -> dict[str, Any]:
        try:
            code = engine.heal(fault_code)
        except UnknownFaultError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FaultExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"status": "healed", "fault_code": code, "telemetry": telemetry.collect()}

    @application.post("/reset")
    def reset_faults() -> dict[str, Any]:
        errors = engine.reset_all()
        if errors:
            raise HTTPException(status_code=500, detail=f"Reset errors: {'; '.join(errors)}")
        return {"status": "reset", "telemetry": telemetry.collect()}

    @application.post("/cli")
    def execute_cli(payload: CliRequest) -> dict[str, Any]:
        return cli_handler.execute(payload.command)

    @application.post("/shutdown")
    def shutdown_local(request: Request) -> dict[str, str]:
        """Allow the local Kubuntu desktop app to stop the server cleanly."""
        host = request.client.host if request.client else None
        if host not in ("127.0.0.1", "::1"):
            raise HTTPException(status_code=403, detail="Shutdown allowed from localhost only.")
        engine.reset_all()
        threading.Timer(0.15, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return {"status": "shutting_down"}

    return application


app = create_app(register_signals=("pytest" not in sys.modules))
