"""Automated tests for System 3 (edge-target-pc3)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from edge_agent import classify_edge_state, create_app, parse_ping_output
from edge_desktop_app import EdgeDesktopApp, EdgeProcessManager, _load_env_ips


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


def test_process_manager_and_env_ips() -> None:
    brain_ip, ctrl_ip, edge_ip = _load_env_ips()
    assert brain_ip == "192.168.1.10"
    assert ctrl_ip == "192.168.1.20"
    assert edge_ip == "192.168.1.30"

    mgr = EdgeProcessManager(Path(__file__).resolve().parent.parent)
    assert Path(mgr.python_exe()).exists()
    assert mgr.is_running is False
    mgr.stop_agent()
    assert mgr.is_running is False


def test_responsive_grid_and_dynamic_zoom() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkinter display unavailable: {exc}")

    root.withdraw()
    app = EdgeDesktopApp(root)
    try:
        app._on_body_resize(SimpleNamespace(width=1200))
        assert app._compact_layout is False
        assert app.body.columnconfigure(0)["minsize"] == 220

        app._on_body_resize(SimpleNamespace(width=900))
        assert app._compact_layout is True
        assert app.body.columnconfigure(0)["minsize"] == 165
        assert app.body.columnconfigure(1)["weight"] == 4

        app._on_tree_resize(SimpleNamespace(width=600))
        col_widths = [app.pkt_tree.column(c, "width") for c in ("no", "time", "state", "rtt", "loss", "alarm")]
        assert all(w >= 32 for w in col_widths)
        assert col_widths[-1] > col_widths[0]

        app._zoom_by(1.25, anchor=(200.0, 120.0))
        assert app._zoom == pytest.approx(1.25)
        assert app.zoom_lbl["text"] == "125%"
        app._reset_view()
        assert app._zoom == 1.0
        assert app._pan_x == 0.0
        assert app._pan_y == 0.0
    finally:
        app._on_close()
