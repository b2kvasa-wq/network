"""Real Linux OS fault injector and safe recovery engine for System 2."""

from __future__ import annotations

import atexit
import signal
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from src.settings import Settings
from src.telecom_service import TelecomService

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class UnknownFaultError(KeyError):
    """Raised when a requested fault code is not in the 9-fault catalog."""


class FaultExecutionError(RuntimeError):
    """Raised when an OS networking command fails during injection or healing."""


@dataclass(frozen=True)
class FaultSpec:
    """Metadata describing one ITU-T X.733 fault scenario."""

    code: str
    name: str
    osi_layer: str
    severity: str
    description: str
    fix_hint: str


FAULT_CATALOG: tuple[FaultSpec, ...] = (
    FaultSpec(
        code="LINK-DOWN-001",
        name="Link Failure",
        osi_layer="Layer 1/2",
        severity="CRITICAL",
        description="Drops forwarded transit packets between Brain and Edge Target while keeping port 9100 open.",
        fix_hint="Remove the FORWARD DROP iptables rules between BRAIN_IP and EDGE_IP.",
    ),
    FaultSpec(
        code="PKT-DROP-002",
        name="Packet Loss",
        osi_layer="Layer 2",
        severity="MAJOR",
        description="Applies 35% random packet loss via tc netem on traffic toward Edge Target.",
        fix_hint="Delete the root tc qdisc on the Wi-Fi interface.",
    ),
    FaultSpec(
        code="LAT-HIGH-003",
        name="High Latency",
        osi_layer="Layer 3/4",
        severity="MAJOR",
        description="Injects 450ms +/- 40ms latency via tc netem on traffic toward Edge Target.",
        fix_hint="Delete the root tc qdisc on the Wi-Fi interface.",
    ),
    FaultSpec(
        code="CONG-Q-004",
        name="Network Congestion",
        osi_layer="Layer 2/3",
        severity="MAJOR",
        description="Throttles Edge Target traffic to 256kbit with 200ms +/- 80ms delay and 10% loss.",
        fix_hint="Delete the root tc qdisc on the Wi-Fi interface.",
    ),
    FaultSpec(
        code="DNS-TIMEOUT-005",
        name="DNS Failure",
        osi_layer="Layer 7",
        severity="MAJOR",
        description="Drops forwarded UDP and TCP port 53 DNS packets.",
        fix_hint="Remove the FORWARD DROP rules for UDP/TCP port 53.",
    ),
    FaultSpec(
        code="DHCP-EXHAUST-006",
        name="DHCP Failure",
        osi_layer="Layer 7",
        severity="MINOR",
        description="Drops forwarded UDP ports 67:68 and exhausts the simulated DHCP lease pool.",
        fix_hint="Remove the FORWARD DROP rule for UDP ports 67:68 and restore the lease pool.",
    ),
    FaultSpec(
        code="BGP-ROUTE-FLAP-007",
        name="Routing Failure",
        osi_layer="Layer 3",
        severity="CRITICAL",
        description="Disables kernel IPv4 forwarding (net.ipv4.ip_forward=0) to sever downstream routes.",
        fix_hint="Re-enable net.ipv4.ip_forward=1 via sysctl.",
    ),
    FaultSpec(
        code="IF-ADMIN-DOWN-009",
        name="Interface Admin Down",
        osi_layer="Layer 1/2",
        severity="CRITICAL",
        description="Sets virtual telecom interface telecom0 DOWN and stops the TCP 8080 telecom worker.",
        fix_hint="Bring telecom0 UP and restart the TCP 8080 telecom service.",
    ),
    FaultSpec(
        code="CFG-MTU-MISMATCH-010",
        name="MTU Mismatch",
        osi_layer="Layer 2/3",
        severity="MAJOR",
        description="Reduces Wi-Fi interface MTU from 1500 to 900 bytes, blackholing large DF packets.",
        fix_hint="Restore Wi-Fi interface MTU back to 1500 bytes.",
    ),
)

FAULT_MAP: dict[str, FaultSpec] = {spec.code: spec for spec in FAULT_CATALOG}
TC_FAULT_CODES: frozenset[str] = frozenset({"PKT-DROP-002", "LAT-HIGH-003", "CONG-Q-004"})


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


class FaultEngine:
    """Thread-safe manager for injecting and healing the 9 ITU-T X.733 faults."""

    def __init__(
        self,
        settings: Settings,
        telecom_service: TelecomService,
        command_runner: CommandRunner | None = None,
        register_signals: bool = True,
    ) -> None:
        self._settings = settings
        self._telecom_service = telecom_service
        self._runner = command_runner or _default_runner
        self._lock = threading.Lock()
        self._active_faults: set[str] = set()
        self._dhcp_pool_free: int = 50
        self._cleanup_registered = False

        self._handlers: dict[str, tuple[Callable[[], None], Callable[[], None]]] = {
            "LINK-DOWN-001": (self._inject_link_down, self._heal_link_down),
            "PKT-DROP-002": (
                lambda: self._apply_edge_netem("PKT-DROP-002", ["loss", "35%"]),
                self._clear_netem,
            ),
            "LAT-HIGH-003": (
                lambda: self._apply_edge_netem("LAT-HIGH-003", ["delay", "450ms", "40ms"]),
                self._clear_netem,
            ),
            "CONG-Q-004": (
                lambda: self._apply_edge_netem(
                    "CONG-Q-004", ["rate", "256kbit", "delay", "200ms", "80ms", "loss", "10%"]
                ),
                self._clear_netem,
            ),
            "DNS-TIMEOUT-005": (self._inject_dns_timeout, self._heal_dns_timeout),
            "DHCP-EXHAUST-006": (self._inject_dhcp_exhaust, self._heal_dhcp_exhaust),
            "BGP-ROUTE-FLAP-007": (self._inject_bgp_flap, self._heal_bgp_flap),
            "IF-ADMIN-DOWN-009": (self._inject_if_down, self._heal_if_down),
            "CFG-MTU-MISMATCH-010": (self._inject_mtu_mismatch, self._heal_mtu_mismatch),
        }

        if register_signals:
            self._register_cleanup_hooks()

    @property
    def active_faults(self) -> list[str]:
        with self._lock:
            return sorted(self._active_faults)

    @property
    def dhcp_pool_free(self) -> int:
        with self._lock:
            return self._dhcp_pool_free

    def list_faults(self) -> list[dict[str, object]]:
        """Return catalog metadata paired with each fault's active state."""
        with self._lock:
            active = set(self._active_faults)
        return [
            {
                "code": spec.code,
                "name": spec.name,
                "osi_layer": spec.osi_layer,
                "severity": spec.severity,
                "description": spec.description,
                "fix_hint": spec.fix_hint,
                "active": spec.code in active,
            }
            for spec in FAULT_CATALOG
        ]

    def inject(self, fault_code: str) -> str:
        """Inject the specified fault code in real time."""
        code = self._validate_code(fault_code)
        with self._lock:
            injector, _ = self._handlers[code]
            injector()
            self._active_faults.add(code)
            self._audit("INJECT", code, "OK")
        return code

    def heal(self, fault_code: str) -> str:
        """Heal the specified fault code and restore affected stack settings."""
        code = self._validate_code(fault_code)
        with self._lock:
            _, healer = self._handlers[code]
            healer()
            self._active_faults.discard(code)
            self._audit("HEAL", code, "OK")
        return code

    def reset_all(self) -> list[str]:
        """Best-effort cleanup restoring all 9 fault domains to healthy defaults."""
        errors: list[str] = []
        with self._lock:
            for code in (
                "LINK-DOWN-001",
                "PKT-DROP-002",
                "DNS-TIMEOUT-005",
                "DHCP-EXHAUST-006",
                "BGP-ROUTE-FLAP-007",
                "IF-ADMIN-DOWN-009",
                "CFG-MTU-MISMATCH-010",
            ):
                try:
                    _, healer = self._handlers[code]
                    healer()
                except Exception as exc:  # pragma: no cover - defensive best-effort cleanup
                    errors.append(f"{code}: {exc}")
            self._active_faults.clear()
            self._dhcp_pool_free = 50
            status = "OK" if not errors else f"PARTIAL ({'; '.join(errors)})"
            self._audit("RESET_ALL", "ALL", status)
        return errors

    def _validate_code(self, fault_code: str) -> str:
        normalized = fault_code.strip().upper()
        if normalized not in self._handlers:
            raise UnknownFaultError(f"Unsupported fault code: {fault_code}")
        return normalized

    def _run_cmd(self, args: list[str], ignore_errors: bool = False) -> subprocess.CompletedProcess[str]:
        try:
            proc = self._runner(args)
        except OSError as exc:
            if ignore_errors:
                return subprocess.CompletedProcess(args, 1, "", str(exc))
            raise FaultExecutionError(f"Failed to execute {' '.join(args)}: {exc}") from exc

        if proc.returncode != 0 and not ignore_errors:
            detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            raise FaultExecutionError(f"Command '{' '.join(args)}' failed: {detail}")
        return proc

    def _ensure_forward_drop(self, rule_args: list[str]) -> None:
        check = self._run_cmd(["iptables", "-C", "FORWARD", *rule_args, "-j", "DROP"], ignore_errors=True)
        if check.returncode != 0:
            self._run_cmd(["iptables", "-I", "FORWARD", "1", *rule_args, "-j", "DROP"])

    def _remove_forward_drop(self, rule_args: list[str]) -> None:
        # Loop briefly in case duplicate rules were added externally
        for _ in range(5):
            check = self._run_cmd(["iptables", "-C", "FORWARD", *rule_args, "-j", "DROP"], ignore_errors=True)
            if check.returncode != 0:
                break
            self._run_cmd(["iptables", "-D", "FORWARD", *rule_args, "-j", "DROP"], ignore_errors=True)

    def _inject_link_down(self) -> None:
        s = self._settings
        self._ensure_forward_drop(["-s", s.BRAIN_IP, "-d", s.EDGE_IP])
        self._ensure_forward_drop(["-s", s.EDGE_IP, "-d", s.BRAIN_IP])

    def _heal_link_down(self) -> None:
        s = self._settings
        self._remove_forward_drop(["-s", s.BRAIN_IP, "-d", s.EDGE_IP])
        self._remove_forward_drop(["-s", s.EDGE_IP, "-d", s.BRAIN_IP])

    def _apply_edge_netem(self, fault_code: str, netem_args: list[str]) -> None:
        iface = self._settings.WIFI_IFACE
        edge_ip = self._settings.EDGE_IP

        # Only one root qdisc can exist on an interface; replace previous tc fault cleanly.
        self._run_cmd(["tc", "qdisc", "del", "dev", iface, "root"], ignore_errors=True)
        for tc_code in TC_FAULT_CODES:
            self._active_faults.discard(tc_code)

        self._run_cmd(
            [
                "tc",
                "qdisc",
                "add",
                "dev",
                iface,
                "root",
                "handle",
                "1:",
                "prio",
                "bands",
                "3",
                "priomap",
                *["0"] * 16,
            ]
        )
        self._run_cmd(
            ["tc", "qdisc", "add", "dev", iface, "parent", "1:3", "handle", "30:", "netem", *netem_args]
        )
        self._run_cmd(
            [
                "tc",
                "filter",
                "add",
                "dev",
                iface,
                "protocol",
                "ip",
                "parent",
                "1:0",
                "prio",
                "1",
                "u32",
                "match",
                "ip",
                "dst",
                f"{edge_ip}/32",
                "flowid",
                "1:3",
            ]
        )
        self._active_faults.add(fault_code)

    def _clear_netem(self) -> None:
        self._run_cmd(["tc", "qdisc", "del", "dev", self._settings.WIFI_IFACE, "root"], ignore_errors=True)
        for tc_code in TC_FAULT_CODES:
            self._active_faults.discard(tc_code)

    def _inject_dns_timeout(self) -> None:
        self._ensure_forward_drop(["-p", "udp", "--dport", "53"])
        self._ensure_forward_drop(["-p", "tcp", "--dport", "53"])

    def _heal_dns_timeout(self) -> None:
        self._remove_forward_drop(["-p", "udp", "--dport", "53"])
        self._remove_forward_drop(["-p", "tcp", "--dport", "53"])

    def _inject_dhcp_exhaust(self) -> None:
        self._ensure_forward_drop(["-p", "udp", "--dport", "67:68"])
        self._dhcp_pool_free = 0

    def _heal_dhcp_exhaust(self) -> None:
        self._remove_forward_drop(["-p", "udp", "--dport", "67:68"])
        self._dhcp_pool_free = 50

    def _inject_bgp_flap(self) -> None:
        self._run_cmd(["sysctl", "-w", "net.ipv4.ip_forward=0"])

    def _heal_bgp_flap(self) -> None:
        self._run_cmd(["sysctl", "-w", "net.ipv4.ip_forward=1"])

    def _inject_if_down(self) -> None:
        self._run_cmd(["ip", "link", "set", self._settings.DUMMY_IFACE, "down"])
        self._telecom_service.stop()

    def _heal_if_down(self) -> None:
        self._run_cmd(["ip", "link", "set", self._settings.DUMMY_IFACE, "up"], ignore_errors=True)
        self._telecom_service.start()

    def _inject_mtu_mismatch(self) -> None:
        self._run_cmd(["ip", "link", "set", self._settings.WIFI_IFACE, "mtu", "900"])

    def _heal_mtu_mismatch(self) -> None:
        self._run_cmd(["ip", "link", "set", self._settings.WIFI_IFACE, "mtu", "1500"])

    def _audit(self, action: str, code: str, result: str) -> None:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        line = f"{timestamp} | {action} | {code} | {result}\n"
        try:
            self._settings.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self._settings.LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass

    def _register_cleanup_hooks(self) -> None:
        if self._cleanup_registered:
            return
        self._cleanup_registered = True
        atexit.register(self.reset_all)

        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                prev_handler = signal.getsignal(sig)

                def _handler(signum: int, frame: object, prev=prev_handler) -> None:
                    self.reset_all()
                    if callable(prev):
                        prev(signum, frame)
                    elif prev == signal.SIG_DFL:
                        raise SystemExit(0)

                signal.signal(sig, _handler)
