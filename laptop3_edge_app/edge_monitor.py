"""Live terminal screen for System 3 (Edge Target) showing cascading faults."""

from __future__ import annotations

import time
import requests

URL = "http://127.0.0.1:9100/health"


def main() -> None:
    print("=" * 76)
    print("  SYSTEM 3: EDGE TARGET (Tower #402) — LIVE CASCADING LINK MONITOR")
    print("=" * 76)
    while True:
        try:
            data = requests.get(URL, timeout=3).json()
            rtt = data.get("upstream_rtt_ms")
            rtt_txt = f"{rtt:.0f} ms" if isinstance(rtt, (int, float)) else "TIMEOUT"
            print(
                f"[{data.get('last_probe_utc') or '--'}] "
                f"Path->{data.get('brain_ip')} via {data.get('controller_ip')} | "
                f"Status: {str(data.get('upstream_status')):<8} | "
                f"RTT: {rtt_txt:<8} | "
                f"Loss: {float(data.get('upstream_loss_pct', 0)):>5.1f}% | "
                f"Alarm: {data.get('edge_alarm')}"
            )
        except Exception as exc:
            print(f"Waiting for edge_agent on :9100 ({exc})")
        time.sleep(2)


if __name__ == "__main__":
    main()
