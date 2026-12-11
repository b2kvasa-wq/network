"""Configuration and ITU-T X.733 catalog definitions for System 1 (Brain)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / "config.env"


def _load_env(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


@dataclass(frozen=True)
class BrainSettings:
    BRAIN_IP: str
    CONTROLLER_IP: str
    EDGE_IP: str
    CONTROL_PORT: int
    TELECOM_PORT: int
    DNS_PORT: int
    BRAIN_PORT: int
    POLL_INTERVAL_SEC: float
    ABSTENTION_THRESHOLD: float
    PROJECT_ROOT: Path
    KB_DIR: Path
    DB_PATH: Path


def load_settings(env_path: Path | None = None) -> BrainSettings:
    file_vals = _load_env(env_path or DEFAULT_ENV_PATH)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_vals.get(key) or default

    data_dir = PROJECT_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    return BrainSettings(
        BRAIN_IP=get("BRAIN_IP", "192.168.1.10"),
        CONTROLLER_IP=get("CONTROLLER_IP", "192.168.1.20"),
        EDGE_IP=get("EDGE_IP", "192.168.1.30"),
        CONTROL_PORT=int(get("CONTROL_PORT", "9100")),
        TELECOM_PORT=int(get("TELECOM_PORT", "8080")),
        DNS_PORT=int(get("DNS_PORT", "53")),
        BRAIN_PORT=int(get("BRAIN_PORT", "8000")),
        POLL_INTERVAL_SEC=float(get("POLL_INTERVAL_SEC", "2.0")),
        ABSTENTION_THRESHOLD=float(get("ABSTENTION_THRESHOLD", "0.55")),
        PROJECT_ROOT=PROJECT_ROOT,
        KB_DIR=PROJECT_ROOT / "kb",
        DB_PATH=data_dir / "noc_tickets.db",
    )


X733_METADATA: dict[str, dict[str, str]] = {
    "LINK-DOWN-001": {
        "name": "Link Failure",
        "osi_layer": "Layer 1/2",
        "eventType": "communicationsAlarm",
        "probableCause": "lossOfSignal",
        "perceivedSeverity": "CRITICAL",
    },
    "PKT-DROP-002": {
        "name": "Packet Loss",
        "osi_layer": "Layer 2",
        "eventType": "qualityOfServiceAlarm",
        "probableCause": "degradedSignal",
        "perceivedSeverity": "MAJOR",
    },
    "LAT-HIGH-003": {
        "name": "High Latency",
        "osi_layer": "Layer 3/4",
        "eventType": "qualityOfServiceAlarm",
        "probableCause": "responseTimeExcessive",
        "perceivedSeverity": "MAJOR",
    },
    "CONG-Q-004": {
        "name": "Network Congestion",
        "osi_layer": "Layer 2/3",
        "eventType": "qualityOfServiceAlarm",
        "probableCause": "congestion",
        "perceivedSeverity": "MAJOR",
    },
    "DNS-TIMEOUT-005": {
        "name": "DNS Failure",
        "osi_layer": "Layer 7",
        "eventType": "processingErrorAlarm",
        "probableCause": "softwareError",
        "perceivedSeverity": "MAJOR",
    },
    "DHCP-EXHAUST-006": {
        "name": "DHCP Failure",
        "osi_layer": "Layer 7",
        "eventType": "processingErrorAlarm",
        "probableCause": "outOfMemory",
        "perceivedSeverity": "MINOR",
    },
    "BGP-ROUTE-FLAP-007": {
        "name": "Routing Failure",
        "osi_layer": "Layer 3",
        "eventType": "communicationsAlarm",
        "probableCause": "routingFailure",
        "perceivedSeverity": "CRITICAL",
    },
    "IF-ADMIN-DOWN-009": {
        "name": "Interface Admin Down",
        "osi_layer": "Layer 1/2",
        "eventType": "equipmentAlarm",
        "probableCause": "interfaceShutdown",
        "perceivedSeverity": "CRITICAL",
    },
    "CFG-MTU-MISMATCH-010": {
        "name": "MTU Mismatch",
        "osi_layer": "Layer 2/3",
        "eventType": "processingErrorAlarm",
        "probableCause": "configurationOrCustomizationError",
        "perceivedSeverity": "MAJOR",
    },
}
