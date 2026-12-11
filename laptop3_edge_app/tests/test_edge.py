"""Automated tests for System 3 (edge-target-pc3)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from edge_agent import classify_edge_state, create_app, parse_ping_output


def test_parse_ping_outputs() -> None:
    win_ok = "Packets: Sent = 3, Received = 3, Lost = 0 (0% loss),\nMinimum = 2ms, Maximum = 5ms, Average = 3ms"
    rtt, loss = parse_ping_output(win_ok, 0)
    assert rtt == 3.0
    assert loss == 0.0

    win_drop = "Packets: Sent = 3, Received = 2, Lost = 1 (33% loss),\nAverage = 460ms"
    rtt2, loss2 = parse_ping_output(win_drop, 0)
    assert rtt2 == 460.0
    assert loss2 == 33.0


def test_classify_edge_state() -> None:
    assert classify_edge_state(5.0, 0.0) == ("UP", "NONE")
    assert classify_edge_state(450.0, 0.0) == ("SLOW", "EDGE-HIGH-LATENCY")
    assert classify_edge_state(20.0, 35.0) == ("DEGRADED", "EDGE-PKT-LOSS")
    assert classify_edge_state(None, 100.0) == ("DOWN", "EDGE-UPSTREAM-TIMEOUT")


def test_edge_health_and_metrics_endpoints() -> None:
    app = create_app(telecom_port=0, dns_port=0, enable_background_probe=False)
    with TestClient(app) as client:
        for path in ("/health", "/metrics"):
            resp = client.get(path)
            assert resp.status_code == 200
            data = resp.json()
            assert data["node_name"] == "edge-target-pc3"
            assert data["edge_ip"] == "192.168.1.30"
            assert data["telecom_port_up"] is True
