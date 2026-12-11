Build the complete Python codebase for `error-controller-pc2` (System 2: Core Transit Router & Real Fault Injector) inside this workspace using Python 3 and FastAPI.

### Architecture & Files to Implement
1. `src/settings.py`: Load `config/network.env` using `python-dotenv` into a typed settings dataclass (`NODE_NAME`, `NODE_ROLE`, `WIFI_IFACE`, `DUMMY_IFACE`, `BRAIN_IP`, `CONTROLLER_IP`, `EDGE_IP`, `CONTROL_PORT`, `TELECOM_PORT`).
2. `src/telecom_service.py`: Lightweight background TCP server on `0.0.0.0:8080` replying `TELECOM-NODE-OK` so System 1 (Brain) can probe live application-layer reachability. Support clean start/stop methods.
3. `src/fault_engine.py`: Thread-safe `FaultEngine` class executing real Linux OS commands (via `subprocess.run`, no shell=True injection risks) for all 9 ITU-T X.733 telecom fault codes while keeping TCP port 9100 exempt:
   - `LINK-DOWN-001` (Link Failure): Insert `iptables -I FORWARD` DROP rules for traffic between `BRAIN_IP` and `EDGE_IP` (both directions). Heal removes those exact rules.
   - `PKT-DROP-002` (Packet Loss): Attach `tc qdisc add dev $WIFI_IFACE root handle 1: prio bands 3 priomap 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0`, attach `netem loss 35%` on `parent 1:3 handle 30:`, and filter ONLY `dst $EDGE_IP/32` into `flowid 1:3` so Brain<->Controller port 9100 remains unaffected. Heal deletes root qdisc.
   - `LAT-HIGH-003` (High Latency): Same `tc prio` + `u32` filter for `dst $EDGE_IP/32` with `netem delay 450ms 40ms`. Heal deletes root qdisc.
   - `CONG-Q-004` (Network Congestion): Same `tc prio` + `u32` filter for `dst $EDGE_IP/32` with `netem rate 256kbit delay 200ms 80ms loss 10%`. Heal deletes root qdisc.
   - `DNS-TIMEOUT-005` (DNS Failure): Insert `iptables -I FORWARD` DROP rules for UDP and TCP `--dport 53`. Heal deletes those rules.
   - `DHCP-EXHAUST-006` (DHCP Failure): Insert `iptables -I FORWARD` DROP rules for UDP `--dport 67:68` AND set internal `dhcp_pool_free = 0`. Heal deletes rules and resets `dhcp_pool_free = 50`.
   - `BGP-ROUTE-FLAP-007` (Routing Failure): Set `sysctl -w net.ipv4.ip_forward=0`. Heal sets `net.ipv4.ip_forward=1`.
   - `IF-ADMIN-DOWN-009` (Interface Admin Down): Run `ip link set $DUMMY_IFACE down` and stop `telecom_service` on port 8080. Heal brings `$DUMMY_IFACE` up and restarts `telecom_service`.
   - `CFG-MTU-MISMATCH-010` (MTU Mismatch): Run `ip link set $WIFI_IFACE mtu 900`. Heal runs `ip link set $WIFI_IFACE mtu 1500`.
   - Register `atexit`, `SIGINT`, and `SIGTERM` handlers calling `reset_all()` so closing the server restores clean network state. Log every inject/heal action with timestamps to `logs/fault_audit.log`.
4. `src/telemetry.py`: Gather real OS state (`ip link show` for MTU & `telecom0` UP/DOWN, `/proc/sys/net/ipv4/ip_forward`, `tc qdisc show`, CPU/RAM via `psutil`, active fault codes, `dhcp_pool_free`, `telecom_port_up`).
5. `src/agent_server.py`: FastAPI app listening on `0.0.0.0:9100` with CORS enabled and endpoints:
   - `GET /health` -> full live telemetry JSON for Brain's 2-second poller
   - `GET /faults` -> list of supported 9 fault codes with descriptions and active status
   - `POST /inject/{fault_code}` -> inject fault and return live telemetry
   - `POST /heal/{fault_code}` -> heal specific fault (used by Brain's Auto-Solve button)
   - `POST /reset` -> clear all active faults immediately
   - `POST /cli` -> accept `{"command": "..."}` for Brain's Guided Manual Solve console, strictly whitelisting safe read/fix commands (`show interface`, `show mtu`, `show route`, `show tc`, `show faults`, `fix <fault_code>`, `reset all`)
6. `cli/fault_panel.py`: Clean interactive terminal menu (`1-9` to toggle/inject each fault, `r` to reset all, `s` to print live `/health` telemetry, `q` to quit) talking to `http://127.0.0.1:9100`.
