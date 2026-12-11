"""FastAPI Mind Controller & Game Console Backend on port 8000 for System 1 (Brain)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.config import BrainSettings, load_settings
from src.database import NOCDatabase
from src.poller import NetworkPoller
from src.rag_engine import HybridRAGEngine


class CliCommandRequest(BaseModel):
    command: str


class RagSearchRequest(BaseModel):
    query: str
    cli_context: str = ""


class AutoSolveRequest(BaseModel):
    alarm_code: str | None = None


def create_brain_app(
    settings: BrainSettings | None = None,
    enable_poller: bool = True,
) -> FastAPI:
    cfg = settings or load_settings()
    rag = HybridRAGEngine(cfg.KB_DIR, abstention_threshold=cfg.ABSTENTION_THRESHOLD)
    db = NOCDatabase(cfg.DB_PATH)
    poller = NetworkPoller(cfg, rag, db)
    static_dir = cfg.PROJECT_ROOT / "static"

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if enable_poller:
            poller.start()
        try:
            yield
        finally:
            if enable_poller:
                poller.stop()

    app = FastAPI(title="Brain NOC Mind Controller & RAG Resolver", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    def serve_dashboard():
        index_file = static_dir / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        return {"status": "ok", "message": "Brain NOC Backend Running"}

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        snap = poller.get_snapshot()
        snap["scoreboard"] = db.get_scoreboard_and_history()
        snap["endpoints"] = {
            "brain_ip": cfg.BRAIN_IP,
            "controller_ip": cfg.CONTROLLER_IP,
            "edge_ip": cfg.EDGE_IP,
        }
        return snap

    @app.post("/api/poll-now")
    def trigger_poll_now() -> dict[str, Any]:
        snap = poller.poll_once()
        snap["scoreboard"] = db.get_scoreboard_and_history()
        return snap

    @app.post("/api/rag/query")
    def query_rag(payload: RagSearchRequest) -> dict[str, Any]:
        return rag.diagnose(symptom_query=payload.query, cli_context=payload.cli_context)

    @app.post("/api/cli")
    def run_noc_cli(payload: CliCommandRequest) -> dict[str, Any]:
        cmd = payload.command.strip()
        if not cmd:
            raise HTTPException(status_code=400, detail="Empty command")

        lower = cmd.lower()
        ctrl_url = f"http://{cfg.CONTROLLER_IP}:{cfg.CONTROL_PORT}"
        try:
            resp = requests.post(f"{ctrl_url}/cli", json={"command": cmd}, timeout=6)
        except requests.RequestException as exc:
            raise HTTPException(status_code=502, detail=f"Cannot reach System 2 ({ctrl_url}): {exc}") from exc

        if not resp.ok:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)

        data = resp.json()
        output = data.get("output", "")
        # M2: Enrich RAG context with diagnostic CLI output
        if lower.startswith("show "):
            poller.add_cli_context(f"{cmd}: {output}")

        # If user manually executed `fix <CODE>` or `reset all`, verify recovery & close ticket
        resolved_ticket = None
        verification = None
        if lower.startswith("fix ") or lower == "reset all":
            code = cmd[4:].strip().upper() if lower.startswith("fix ") else None
            resolved_ticket = db.resolve_active_tickets(alarm_code=code, resolution_mode="MANUAL_CLI")
            verification = poller.poll_once()

        return {
            "ok": True,
            "command": cmd,
            "output": output,
            "resolved_ticket": resolved_ticket,
            "verified_healthy": verification["correlation"]["healthy"] if verification else None,
        }

    @app.post("/api/auto-solve")
    def auto_solve(payload: AutoSolveRequest) -> dict[str, Any]:
        snap = poller.get_snapshot()
        alarm_code = payload.alarm_code or snap["correlation"].get("primary_alarm")
        if not alarm_code:
            raise HTTPException(status_code=400, detail="No active fault detected to Auto-Solve.")

        # Enforce M8 Abstention Gate if RAG abstained
        diag = snap.get("rag_diagnosis") or rag.diagnose(alarm_code=alarm_code)
        if diag.get("abstained") or not diag.get("auto_heal_available"):
            raise HTTPException(
                status_code=409,
                detail="M8 Safety Gate: RAG confidence below 0.55 threshold; Auto-Solve disabled.",
            )

        ctrl_url = f"http://{cfg.CONTROLLER_IP}:{cfg.CONTROL_PORT}"
        try:
            resp = requests.post(f"{ctrl_url}/heal/{alarm_code}", timeout=8)
        except requests.RequestException as exc:
            raise HTTPException(status_code=502, detail=f"Cannot reach System 2 ({ctrl_url}): {exc}") from exc

        if not resp.ok:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)

        # Resolve ticket and run M8 post-fix live verification probe
        ticket = db.resolve_active_tickets(alarm_code=alarm_code, resolution_mode="AUTO_SOLVE")
        verified = poller.poll_once()
        return {
            "status": "auto_solved",
            "alarm_code": alarm_code,
            "verified_healthy": verified["correlation"]["healthy"],
            "ticket": ticket,
            "snapshot": verified,
        }

    @app.get("/api/export/postmortem")
    def export_postmortem(ticket_ref: str | None = None):
        md = db.export_postmortem_markdown(ticket_ref)
        return PlainTextResponse(
            md,
            media_type="text/markdown",
            headers={"Content-Disposition": "attachment; filename=noc_postmortem.md"},
        )

    @app.get("/api/export/itsm")
    def export_itsm(ticket_ref: str | None = None):
        data = db.export_itsm_json(ticket_ref)
        return JSONResponse(
            data,
            headers={"Content-Disposition": "attachment; filename=noc_itsm_ticket.json"},
        )

    return app


app = create_brain_app()
