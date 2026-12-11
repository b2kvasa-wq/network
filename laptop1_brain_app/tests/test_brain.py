"""Automated tests for System 1 (brain-noc-pc1) RAG, Correlator, DB, and FastAPI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from src.config import BrainSettings, load_settings
from src.correlator import correlate_network_state
from src.database import NOCDatabase
from src.rag_engine import HybridRAGEngine
from src.server import create_brain_app


def _make_settings(tmp_path: Path) -> BrainSettings:
    base = load_settings()
    return BrainSettings(
        BRAIN_IP=base.BRAIN_IP,
        CONTROLLER_IP=base.CONTROLLER_IP,
        EDGE_IP=base.EDGE_IP,
        CONTROL_PORT=base.CONTROL_PORT,
        TELECOM_PORT=base.TELECOM_PORT,
        DNS_PORT=base.DNS_PORT,
        BRAIN_PORT=base.BRAIN_PORT,
        POLL_INTERVAL_SEC=2.0,
        ABSTENTION_THRESHOLD=0.55,
        PROJECT_ROOT=base.PROJECT_ROOT,
        KB_DIR=base.KB_DIR,
        DB_PATH=tmp_path / "test_noc.db",
    )


def test_rag_fast_path_hybrid_and_abstention() -> None:
    base = load_settings()
    rag = HybridRAGEngine(base.KB_DIR, abstention_threshold=0.55)

    # M6 Fast Path for exact alarm code
    fast = rag.diagnose(alarm_code="CFG-MTU-MISMATCH-010")
    assert fast["path_used"] == "FAST_PATH_CATALOG"
    assert fast["abstained"] is False
    assert fast["confidence"] >= 0.9
    assert any(c["source_id"] == "INC-8818" for c in fast["citations"])

    # M4/M5 Hybrid RRF Path for natural-language symptom
    hybrid = rag.diagnose(symptom_query="small pings work but 1472 DF large packets blackhole")
    assert hybrid["path_used"] == "HYBRID_RRF"
    assert hybrid["alarm_code"] == "CFG-MTU-MISMATCH-010"
    assert hybrid["abstained"] is False

    # M8 Abstention on unrelated gibberish below 0.55
    abstain = rag.diagnose(symptom_query="banana spacecraft quantum pudding")
    assert abstain["abstained"] is True
    assert abstain["auto_heal_available"] is False


def test_correlator_separates_primary_and_secondary() -> None:
    probe = {
        "ctrl_agent_ok": True,
        "edge_agent_ok": False,
        "ctrl_icmp_ok": True,
        "edge_icmp_ok": False,
        "edge_loss_pct": 100.0,
        "edge_rtt_ms": None,
        "edge_df_1472_ok": False,
        "ctrl_telecom_ok": True,
        "dns_ok": True,
    }
    ctrl_health = {"ip_forward": 0, "wifi_mtu": 1500, "dummy_state": "UP", "dhcp_pool_free": 50, "active_faults": ["BGP-ROUTE-FLAP-007"]}
    edge_health = {"edge_alarm": "EDGE-UPSTREAM-TIMEOUT"}

    corr = correlate_network_state(probe, ctrl_health, edge_health)
    assert corr["healthy"] is False
    assert corr["primary_alarm"] == "BGP-ROUTE-FLAP-007"
    assert "EDGE-UPSTREAM-TIMEOUT" in corr["secondary_alarms"]
    assert corr["blast_radius_pct"] == 100


def test_correlator_blind_wire_detection_without_active_faults() -> None:
    base_ctrl = {"ip_forward": 1, "wifi_mtu": 1500, "dummy_state": "UP", "dhcp_pool_free": 50, "tc_qdisc": "", "active_faults": []}

    # MTU mismatch purely from DF-1472 probe failure
    mtu = correlate_network_state(
        {"ctrl_agent_ok": True, "ctrl_icmp_ok": True, "edge_icmp_ok": True, "edge_df_1472_ok": False, "ctrl_telecom_ok": True, "dns_ok": True, "edge_loss_pct": 0.0, "edge_rtt_ms": 4.0},
        base_ctrl, None,
    )
    assert mtu["primary_alarm"] == "CFG-MTU-MISMATCH-010"

    # Congestion purely from combined RTT + loss wire signature
    cong = correlate_network_state(
        {"ctrl_agent_ok": True, "ctrl_icmp_ok": True, "edge_icmp_ok": True, "edge_df_1472_ok": True, "ctrl_telecom_ok": True, "dns_ok": True, "edge_loss_pct": 12.0, "edge_rtt_ms": 220.0},
        base_ctrl, None,
    )
    assert cong["primary_alarm"] == "CONG-Q-004"

    # DNS failure purely from UDP 53 timeout while IP pings pass
    dns = correlate_network_state(
        {"ctrl_agent_ok": True, "ctrl_icmp_ok": True, "edge_icmp_ok": True, "edge_df_1472_ok": True, "ctrl_telecom_ok": True, "dns_ok": False, "edge_loss_pct": 0.0, "edge_rtt_ms": 3.0},
        base_ctrl, None,
    )
    assert dns["primary_alarm"] == "DNS-TIMEOUT-005"


def test_database_and_server_endpoints(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = NOCDatabase(settings.DB_PATH)
    opened = db.open_or_get_active_ticket(
        alarm_code="CFG-MTU-MISMATCH-010",
        osi_layer="Layer 2/3",
        severity="MAJOR",
        source_node="CoreRouter-B (192.168.1.20)",
        blast_radius_pct=100,
        confidence=0.96,
        root_cause="MTU reduced to 900",
        citations=[{"source_id": "MAN-CISCO-L23-010", "vendor": "Cisco", "title": "MTU"}],
    )
    assert opened["status"] == "OPEN"
    resolved = db.resolve_active_tickets("CFG-MTU-MISMATCH-010", "AUTO_SOLVE")
    assert resolved is not None and resolved["status"] == "RESOLVED"
    assert resolved["points_awarded"] > 0
    assert "INCIDENT" in db.export_postmortem_markdown(opened["ticket_ref"]).upper()
    assert db.export_itsm_json(opened["ticket_ref"])["incident_number"] == opened["ticket_ref"]

    app = create_brain_app(settings=settings, enable_poller=False)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        state = client.get("/api/state")
        assert state.status_code == 200
        assert "scoreboard" in state.json()

        rag_resp = client.post("/api/rag/query", json={"query": "35% packet loss on edge"})
        assert rag_resp.status_code == 200
        assert rag_resp.json()["alarm_code"] == "PKT-DROP-002"

        mock_resp = MagicMock(ok=True, status_code=200)
        mock_resp.json.return_value = {"status": "healed", "fault_code": "PKT-DROP-002"}
        with patch("src.server.requests.post", return_value=mock_resp), patch(
            "src.poller.NetworkPoller.poll_once",
            return_value={"correlation": {"healthy": True}, "probe": {}, "history": []},
        ):
            heal_resp = client.post("/api/auto-solve", json={"alarm_code": "PKT-DROP-002"})
            assert heal_resp.status_code == 200
            assert heal_resp.json()["verified_healthy"] is True
