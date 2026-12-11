"""OOP Root-Cause Correlation & Blast-Radius Engine for the 3-laptop chain."""

from __future__ import annotations

from typing import Any

from src.config import X733_METADATA


class AlarmCorrelationEngine:
    """Separates primary root-cause faults on System 2 from downstream System 3 symptoms."""

    _DOWNSTREAM_IMPACT_CODES: frozenset[str] = frozenset(
        {
            "LINK-DOWN-001",
            "PKT-DROP-002",
            "LAT-HIGH-003",
            "CONG-Q-004",
            "DNS-TIMEOUT-005",
            "BGP-ROUTE-FLAP-007",
            "CFG-MTU-MISMATCH-010",
        }
    )

    def __init__(self, controller_label: str = "CoreRouter-B (192.168.1.20)", edge_label: str = "EdgeRouter-D / Tower-402 (192.168.1.30)") -> None:
        self._controller_label = controller_label
        self._edge_label = edge_label

    @staticmethod
    def _collect_secondary_alarms(probe: dict[str, Any], edge_health: dict[str, Any] | None) -> list[str]:
        if edge_health and edge_health.get("edge_alarm") and edge_health["edge_alarm"] != "NONE":
            return [str(edge_health["edge_alarm"])]
        if not probe.get("edge_icmp_ok", True):
            return ["EDGE-UPSTREAM-TIMEOUT"]
        if (probe.get("edge_loss_pct") or 0) >= 15.0:
            return ["EDGE-PKT-LOSS"]
        if (probe.get("edge_rtt_ms") or 0) >= 300.0:
            return ["EDGE-HIGH-LATENCY"]
        return []

    @staticmethod
    def _detect_primary_fault(
        probe: dict[str, Any],
        ctrl_health: dict[str, Any] | None,
    ) -> tuple[str | None, list[str]]:
        ctrl_reachable = bool(probe.get("ctrl_agent_ok", False))
        ctrl_icmp = bool(probe.get("ctrl_icmp_ok", False))
        edge_icmp = bool(probe.get("edge_icmp_ok", False))
        edge_loss = float(probe.get("edge_loss_pct") or 0.0)
        edge_rtt = probe.get("edge_rtt_ms")
        df_1472_ok = bool(probe.get("edge_df_1472_ok", True))
        ctrl_telecom_ok = bool(probe.get("ctrl_telecom_ok", True))
        dns_ok = bool(probe.get("dns_ok", True))

        if ctrl_reachable and ctrl_health is not None:
            ctrl_active = list(ctrl_health.get("active_faults") or [])
            if ctrl_health.get("ip_forward") == 0:
                return "BGP-ROUTE-FLAP-007", ["Hop 1 reachable, net.ipv4.ip_forward=0 on CoreRouter-B"]
            if ctrl_health.get("wifi_mtu") is not None and int(ctrl_health["wifi_mtu"]) < 1500:
                return "CFG-MTU-MISMATCH-010", [f"CoreRouter-B MTU={ctrl_health['wifi_mtu']} (<1500) and DF-1472 probe={df_1472_ok}"]
            if ctrl_health.get("dummy_state") == "DOWN" or not ctrl_telecom_ok:
                return "IF-ADMIN-DOWN-009", ["Virtual interface telecom0 DOWN / port 8080 Connection Refused"]
            if ctrl_health.get("dhcp_pool_free", 50) == 0:
                return "DHCP-EXHAUST-006", ["CoreRouter-B DHCP lease pool exhausted (0 free)"]
            if not dns_ok or "DNS-TIMEOUT-005" in ctrl_active:
                return "DNS-TIMEOUT-005", ["DNS UDP port 53 lookup timed out while IP pings passed"]
            if "CONG-Q-004" in ctrl_active:
                return "CONG-Q-004", ["Bandwidth rate-limit + jitter + loss detected on CoreRouter-B queue"]
            if "LAT-HIGH-003" in ctrl_active or (edge_rtt is not None and edge_rtt >= 300.0 and edge_loss < 15.0):
                return "LAT-HIGH-003", [f"End-to-end RTT spiked to {edge_rtt} ms (> 300 ms SLA)"]
            if "PKT-DROP-002" in ctrl_active or (15.0 <= edge_loss < 99.0):
                return "PKT-DROP-002", [f"Live ICMP packet loss to Edge Target is {edge_loss:.1f}%"]
            if "LINK-DOWN-001" in ctrl_active or (ctrl_icmp and not edge_icmp):
                return "LINK-DOWN-001", ["CoreRouter-B alive on port 9100 while Edge Target transit traffic is 100% dropped"]
            return None, []

        # Fallback if System 2 control agent itself isn't reachable
        if ctrl_icmp and not df_1472_ok and edge_icmp:
            return "CFG-MTU-MISMATCH-010", ["Small pings pass while 1472-byte DF probe fails"]
        if ctrl_icmp and not edge_icmp:
            return "LINK-DOWN-001", ["Hop 1 reachable, Hop 2 unreachable"]
        if edge_loss >= 15.0:
            return "PKT-DROP-002", [f"Edge packet loss {edge_loss:.1f}%"]
        if edge_rtt is not None and edge_rtt >= 300.0:
            return "LAT-HIGH-003", [f"Edge RTT {edge_rtt} ms"]
        return None, []

    def correlate(
        self,
        probe: dict[str, Any],
        ctrl_health: dict[str, Any] | None,
        edge_health: dict[str, Any] | None,
    ) -> dict[str, Any]:
        secondary = self._collect_secondary_alarms(probe, edge_health)
        primary_code, evidence = self._detect_primary_fault(probe, ctrl_health)

        if not primary_code:
            return {
                "healthy": True,
                "primary_alarm": None,
                "secondary_alarms": [],
                "blast_radius_pct": 0,
                "affected_nodes": [],
                "source_node": None,
                "x733": None,
                "evidence": ["All multi-hop probes healthy"],
                "remediation_order": [],
            }

        impacted = [self._controller_label]
        if secondary or primary_code in self._DOWNSTREAM_IMPACT_CODES:
            impacted.append(self._edge_label)

        blast_radius = 100 if len(impacted) >= 2 else 50
        meta = X733_METADATA.get(primary_code, {})
        return {
            "healthy": False,
            "primary_alarm": primary_code,
            "secondary_alarms": secondary,
            "blast_radius_pct": blast_radius,
            "affected_nodes": impacted,
            "source_node": self._controller_label,
            "x733": {
                "alarmCode": primary_code,
                "eventType": meta.get("eventType", "communicationsAlarm"),
                "probableCause": meta.get("probableCause", "unknown"),
                "perceivedSeverity": meta.get("perceivedSeverity", "MAJOR"),
                "objectInstance": "CoreRouter-B:wlx60156f38356d",
                "specificProblem": meta.get("name", primary_code),
            },
            "evidence": evidence,
            "remediation_order": [
                f"1. {self._controller_label} — Primary Root Cause",
                f"2. {self._edge_label} — Verify Downstream Auto-Recovery",
            ],
        }


_DEFAULT_CORRELATOR = AlarmCorrelationEngine()


def correlate_network_state(
    probe: dict[str, Any],
    ctrl_health: dict[str, Any] | None,
    edge_health: dict[str, Any] | None,
) -> dict[str, Any]:
    """Functional wrapper delegating to AlarmCorrelationEngine."""
    return _DEFAULT_CORRELATOR.correlate(probe, ctrl_health, edge_health)
