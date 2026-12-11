"""Interactive terminal fault-injector menu for Error Controller PC 2."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import requests

# Allow running directly as `python cli/fault_panel.py` from workspace root
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.settings import load_settings  # noqa: E402


def _fetch_faults(base_url: str) -> list[dict[str, Any]]:
    resp = requests.get(f"{base_url}/faults", timeout=5)
    resp.raise_for_status()
    return resp.json().get("faults", [])


def _print_menu(faults: list[dict[str, Any]]) -> None:
    print("\n" + "=" * 68)
    print("  ERROR CONTROLLER PC 2 — REAL-TIME FAULT INJECTOR PANEL")
    print("=" * 68)
    for idx, fault in enumerate(faults, start=1):
        badge = "[ACTIVE]" if fault.get("active") else "[  OK  ]"
        print(
            f"  [{idx}] {badge} {fault['code']:<20} | {fault['name']:<20} ({fault['osi_layer']})"
        )
    print("-" * 68)
    print("  [1-9] Toggle/Inject Fault   [s] Live Health   [r] Reset All   [q] Quit")
    print("=" * 68)


def _print_health(base_url: str) -> None:
    resp = requests.get(f"{base_url}/health", timeout=5)
    resp.raise_for_status()
    print("\n--- LIVE TELEMETRY (/health) ---")
    print(json.dumps(resp.json(), indent=2))


def main() -> int:
    settings = load_settings()
    base_url = f"http://127.0.0.1:{settings.CONTROL_PORT}"

    while True:
        try:
            faults = _fetch_faults(base_url)
        except requests.RequestException as exc:
            print(f"\nCannot reach agent server at {base_url}: {exc}")
            print("Start it first with: sudo .venv/bin/python -m uvicorn src.agent_server:app --host 0.0.0.0 --port 9100")
            return 1

        _print_menu(faults)
        try:
            choice = input("Select action > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting fault panel.")
            return 0

        if choice == "q":
            print("Exiting fault panel.")
            return 0

        if choice == "s":
            try:
                _print_health(base_url)
            except requests.RequestException as exc:
                print(f"Error fetching health: {exc}")
            continue

        if choice == "r":
            try:
                resp = requests.post(f"{base_url}/reset", timeout=10)
                resp.raise_for_status()
                print("\n[OK] All faults cleared and OS defaults restored.")
            except requests.RequestException as exc:
                print(f"\n[ERR] Reset failed: {exc}")
            continue

        if choice.isdigit():
            index = int(choice) - 1
            if 0 <= index < len(faults):
                selected = faults[index]
                code = selected["code"]
                action = "heal" if selected.get("active") else "inject"
                try:
                    resp = requests.post(f"{base_url}/{action}/{code}", timeout=10)
                    if resp.ok:
                        print(f"\n[OK] {action.upper()} succeeded for {code}.")
                    else:
                        print(f"\n[ERR] {action.upper()} failed ({resp.status_code}): {resp.text}")
                except requests.RequestException as exc:
                    print(f"\n[ERR] Request failed: {exc}")
                continue

        print("\nInvalid selection. Enter 1-9, s, r, or q.")


if __name__ == "__main__":
    raise SystemExit(main())
