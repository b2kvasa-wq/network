"""Configuration loader for error-controller-pc2."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / "config" / "network.env"


@dataclass(frozen=True)
class Settings:
    """Typed runtime configuration loaded from config/network.env."""

    NODE_NAME: str
    NODE_ROLE: str
    WIFI_IFACE: str
    DUMMY_IFACE: str
    BRAIN_IP: str
    CONTROLLER_IP: str
    EDGE_IP: str
    CONTROL_PORT: int
    TELECOM_PORT: int
    PROJECT_ROOT: Path
    LOG_FILE: Path


def _get_value(file_values: dict[str, str | None], key: str, default: str) -> str:
    env_val = os.environ.get(key)
    if env_val is not None and env_val != "":
        return env_val
    file_val = file_values.get(key)
    if file_val is not None and file_val != "":
        return file_val
    return default


def load_settings(env_path: Path | None = None) -> Settings:
    """Load settings from config/network.env with environment overrides."""
    target_env = env_path or DEFAULT_ENV_PATH
    file_values = dotenv_values(target_env) if target_env.exists() else {}
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        NODE_NAME=_get_value(file_values, "NODE_NAME", "error-controller-pc2"),
        NODE_ROLE=_get_value(file_values, "NODE_ROLE", "CoreRouter-B"),
        WIFI_IFACE=_get_value(file_values, "WIFI_IFACE", "wlx60156f38356d"),
        DUMMY_IFACE=_get_value(file_values, "DUMMY_IFACE", "telecom0"),
        BRAIN_IP=_get_value(file_values, "BRAIN_IP", "192.168.1.10"),
        CONTROLLER_IP=_get_value(file_values, "CONTROLLER_IP", "192.168.1.20"),
        EDGE_IP=_get_value(file_values, "EDGE_IP", "192.168.1.30"),
        CONTROL_PORT=int(_get_value(file_values, "CONTROL_PORT", "9100")),
        TELECOM_PORT=int(_get_value(file_values, "TELECOM_PORT", "8080")),
        PROJECT_ROOT=PROJECT_ROOT,
        LOG_FILE=log_dir / "fault_audit.log",
    )
