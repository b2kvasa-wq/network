"""SQLite (WAL mode) incident ticket, game score, and Post-Mortem/ITSM exporter."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class NOCDatabase:
    """Thread-safe SQLite store in WAL mode for tickets and scoreboard metrics."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_ref TEXT NOT NULL UNIQUE,
                    alarm_code TEXT NOT NULL,
                    osi_layer TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    source_node TEXT NOT NULL,
                    blast_radius_pct INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    resolution_mode TEXT,
                    confidence REAL,
                    opened_at TEXT NOT NULL,
                    resolved_at TEXT,
                    mttr_sec REAL,
                    points_awarded INTEGER DEFAULT 0,
                    root_cause TEXT,
                    citations_json TEXT
                )
                """
            )
            conn.commit()

    def open_or_get_active_ticket(
        self,
        alarm_code: str,
        osi_layer: str,
        severity: str,
        source_node: str,
        blast_radius_pct: int,
        confidence: float,
        root_cause: str,
        citations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE status = 'OPEN' AND alarm_code = ? ORDER BY id DESC LIMIT 1",
                (alarm_code,),
            ).fetchone()
            if row is not None:
                return dict(row)

            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] + 1
            ticket_ref = f"NOC-{1000 + count}"
            conn.execute(
                """
                INSERT INTO tickets (
                    ticket_ref, alarm_code, osi_layer, severity, source_node,
                    blast_radius_pct, status, confidence, opened_at, root_cause, citations_json
                ) VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?)
                """,
                (
                    ticket_ref,
                    alarm_code,
                    osi_layer,
                    severity,
                    source_node,
                    blast_radius_pct,
                    confidence,
                    now_iso,
                    root_cause,
                    json.dumps(citations),
                ),
            )
            conn.commit()
            created = conn.execute(
                "SELECT * FROM tickets WHERE ticket_ref = ?", (ticket_ref,)
            ).fetchone()
            return dict(created)

    def resolve_active_tickets(
        self,
        alarm_code: str | None = None,
        resolution_mode: str = "AUTO_SOLVE",
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connect() as conn:
            if alarm_code:
                row = conn.execute(
                    "SELECT * FROM tickets WHERE status = 'OPEN' AND alarm_code = ? ORDER BY id DESC LIMIT 1",
                    (alarm_code,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM tickets WHERE status = 'OPEN' ORDER BY id DESC LIMIT 1"
                ).fetchone()
            if row is None:
                return None

            opened = datetime.strptime(row["opened_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            mttr = max(0.5, round((now - opened).total_seconds(), 1))
            base = 250 if resolution_mode == "MANUAL_CLI" else 150
            speed_bonus = max(20, int(120 - mttr))
            points = base + speed_bonus

            conn.execute(
                """
                UPDATE tickets
                SET status = 'RESOLVED', resolution_mode = ?, resolved_at = ?,
                    mttr_sec = ?, points_awarded = ?
                WHERE id = ?
                """,
                (resolution_mode, now_iso, mttr, points, row["id"]),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (row["id"],)).fetchone()
            return dict(updated)

    def get_scoreboard_and_history(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 25").fetchall()
            ]
            stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_tickets,
                    SUM(CASE WHEN status = 'RESOLVED' THEN 1 ELSE 0 END) AS resolved_count,
                    COALESCE(SUM(points_awarded), 0) AS total_score,
                    COALESCE(AVG(mttr_sec), 0) AS avg_mttr_sec
                FROM tickets
                """
            ).fetchone()
        return {
            "total_tickets": stats["total_tickets"] or 0,
            "resolved_count": stats["resolved_count"] or 0,
            "total_score": stats["total_score"] or 0,
            "avg_mttr_sec": round(float(stats["avg_mttr_sec"] or 0.0), 1),
            "tickets": rows,
        }

    def export_postmortem_markdown(self, ticket_ref: str | None = None) -> str:
        with self._connect() as conn:
            if ticket_ref:
                row = conn.execute("SELECT * FROM tickets WHERE ticket_ref = ?", (ticket_ref,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return "# Post-Mortem Report\n\nNo incidents recorded yet.\n"

        t = dict(row)
        citations = json.loads(t.get("citations_json") or "[]")
        cite_lines = "\n".join(
            f"- **{c['source_id']}** ({c['vendor']}): {c['title']}" for c in citations
        ) or "- None"
        return (
            f"# Incident Post-Mortem — {t['ticket_ref']}\n\n"
            f"- **Alarm Code:** `{t['alarm_code']}` ({t['osi_layer']})\n"
            f"- **Severity:** {t['severity']}\n"
            f"- **Source Node:** {t['source_node']}\n"
            f"- **Blast Radius:** {t['blast_radius_pct']}%\n"
            f"- **Status:** {t['status']} ({t.get('resolution_mode') or 'PENDING'})\n"
            f"- **Opened:** {t['opened_at']}\n"
            f"- **Resolved:** {t.get('resolved_at') or 'OPEN'}\n"
            f"- **MTTR:** {t.get('mttr_sec') or '--'} sec\n"
            f"- **Score Awarded:** {t.get('points_awarded') or 0}\n"
            f"- **RAG Confidence:** {t.get('confidence')}\n\n"
            f"## Root Cause\n{t.get('root_cause')}\n\n"
            f"## Grounded RAG Citations\n{cite_lines}\n"
        )

    def export_itsm_json(self, ticket_ref: str | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            if ticket_ref:
                row = conn.execute("SELECT * FROM tickets WHERE ticket_ref = ?", (ticket_ref,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return {"status": "empty", "message": "No tickets recorded yet."}
        t = dict(row)
        return {
            "itsm_system": "ServiceNow/Jira-Compatible-Export",
            "incident_number": t["ticket_ref"],
            "short_description": f"[{t['alarm_code']}] Fault on {t['source_node']}",
            "priority": t["severity"],
            "state": t["status"],
            "cmdb_ci": t["source_node"],
            "osi_layer": t["osi_layer"],
            "blast_radius_percent": t["blast_radius_pct"],
            "resolution_method": t.get("resolution_mode"),
            "mttr_seconds": t.get("mttr_sec"),
            "root_cause": t.get("root_cause"),
            "opened_at": t["opened_at"],
            "closed_at": t.get("resolved_at"),
            "evidence_citations": json.loads(t.get("citations_json") or "[]"),
        }
