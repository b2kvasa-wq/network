"""OOP Desktop GUI App for System 1 (Brain NOC Controller & RAG Game — ASUS ROG Windows)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import scrolledtext

PROJECT_ROOT = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:8000"


class BrainProcessManager:
    """Handles PowerShell network setup, Brain uvicorn lifecycle, and DHCP reset."""

    def __init__(self, root_dir: Path) -> None:
        self._root = root_dir
        self._proc: subprocess.Popen[str] | None = None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def python_exe(self) -> str:
        venv_py = self._root / ".venv" / "Scripts" / "python.exe"
        return str(venv_py) if venv_py.exists() else sys.executable

    def run_ps_script(self, script_name: str, log_cb) -> None:
        script = self._root / script_name
        if script.exists() and sys.platform.startswith("win"):
            proc = subprocess.run(
                ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                cwd=str(self._root),
                capture_output=True,
                text=True,
                check=False,
            )
            for line in (proc.stdout or "").splitlines():
                if line.strip():
                    log_cb(line.strip())
            if proc.returncode != 0 and proc.stderr:
                log_cb(f"[WARN] {script_name}: {proc.stderr.strip()}")

    def start_server(self, log_cb) -> None:
        if self.is_running:
            log_cb("[INFO] Brain NOC server already running.")
            return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            [self.python_exe(), "-m", "uvicorn", "src.server:app", "--host", "0.0.0.0", "--port", "8000"],
            cwd=str(self._root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=flags,
        )
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            if line.strip():
                log_cb(line.strip())

    def stop_server(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None


class BrainDesktopApp:
    """Tkinter Brain NOC launcher & live status monitor with auto-browser launch."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("System 1 — Brain NOC & RAG Resolver (Desktop App)")
        self.root.geometry("780x560")
        self.root.configure(bg="#0b1120")
        self._mgr = BrainProcessManager(PROJECT_ROOT)
        self._opened_browser = False

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_loop()

    def _build_ui(self) -> None:
        tk.Label(
            self.root,
            text="SYSTEM 1: BRAIN NOC CONTROLLER & RAG RESOLVER (192.168.1.10)",
            font=("Segoe UI", 13, "bold"),
            fg="#38bdf8",
            bg="#0b1120",
        ).pack(pady=(14, 6))

        self.status_banner = tk.Label(
            self.root,
            text="STATUS: STOPPED (Click START BRAIN NOC to configure & launch)",
            font=("Segoe UI", 11, "bold"),
            fg="#e2e8f0",
            bg="#1e293b",
            pady=10,
            width=74,
        )
        self.status_banner.pack(padx=16, pady=6, fill=tk.X)

        btn_frame = tk.Frame(self.root, bg="#0b1120")
        btn_frame.pack(pady=8)

        self.start_btn = tk.Button(
            btn_frame,
            text="▶  START BRAIN NOC",
            font=("Segoe UI", 11, "bold"),
            bg="#059669",
            fg="white",
            activebackground="#047857",
            padx=18,
            pady=10,
            bd=0,
            cursor="hand2",
            command=self._on_start,
        )
        self.start_btn.pack(side=tk.LEFT, padx=6)

        self.open_btn = tk.Button(
            btn_frame,
            text="🌐  OPEN GAME DASHBOARD",
            font=("Segoe UI", 11, "bold"),
            bg="#0284c7",
            fg="white",
            activebackground="#0369a1",
            padx=18,
            pady=10,
            bd=0,
            cursor="hand2",
            command=lambda: webbrowser.open(BASE_URL),
        )
        self.open_btn.pack(side=tk.LEFT, padx=6)

        self.stop_btn = tk.Button(
            btn_frame,
            text="⏹  STOP & RESTORE WIFI",
            font=("Segoe UI", 11, "bold"),
            bg="#dc2626",
            fg="white",
            activebackground="#b91c1c",
            padx=18,
            pady=10,
            bd=0,
            cursor="hand2",
            command=self._on_stop,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=6)

        self.metrics_lbl = tk.Label(
            self.root,
            text="Controller: -- | Edge: -- | Active Alarm: NONE | Game Score: 0 | Resolved: 0",
            font=("Consolas", 10, "bold"),
            fg="#cbd5e1",
            bg="#111a2e",
            pady=10,
            padx=10,
        )
        self.metrics_lbl.pack(padx=16, pady=8, fill=tk.X)

        tk.Label(
            self.root,
            text="Brain Controller Setup & Server Log:",
            font=("Segoe UI", 9, "bold"),
            fg="#94a3b8",
            bg="#0b1120",
            anchor="w",
        ).pack(padx=16, fill=tk.X)

        self.log_box = scrolledtext.ScrolledText(
            self.root, bg="#070b14", fg="#a7f3d0", font=("Consolas", 9), height=16, bd=1
        )
        self.log_box.pack(padx=16, pady=(4, 14), fill=tk.BOTH, expand=True)

    def _log(self, msg: str) -> None:
        self.root.after(0, lambda: (self.log_box.insert(tk.END, msg + "\n"), self.log_box.see(tk.END)))

    def _set_banner(self, text: str, bg: str, fg: str = "white") -> None:
        self.root.after(0, lambda: self.status_banner.config(text=text, bg=bg, fg=fg))

    def _on_start(self) -> None:
        self.start_btn.config(state=tk.DISABLED)
        self._opened_browser = False
        self._log("[START] Configuring static IP 192.168.1.10, firewall, route, and RAG packages...")

        def worker() -> None:
            try:
                self._mgr.run_ps_script("setup_windows.ps1", self._log)
                self._log("[LAUNCH] Starting Brain NOC & RAG Server on http://127.0.0.1:8000 ...")
                self._mgr.start_server(self._log)
            except Exception as exc:
                self._log(f"[ERROR] {exc}")
            finally:
                self.root.after(0, lambda: self.start_btn.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_stop(self) -> None:
        self._log("[STOP] Stopping Brain NOC server and restoring DHCP Wi-Fi...")
        self._mgr.stop_server()

        def cleanup() -> None:
            self._mgr.run_ps_script("reset_network.ps1", self._log)
            self._set_banner("STATUS: STOPPED & WIFI RESTORED", "#1e293b", "#e2e8f0")

        threading.Thread(target=cleanup, daemon=True).start()

    def _poll_loop(self) -> None:
        def fetch() -> None:
            try:
                with urllib.request.urlopen(f"{BASE_URL}/api/state", timeout=1.2) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if self._mgr.is_running and not self._opened_browser:
                    self._opened_browser = True
                    self.root.after(0, lambda: webbrowser.open(BASE_URL))

                corr = data.get("correlation") or {}
                probe = data.get("probe") or {}
                sb = data.get("scoreboard") or {}
                healthy = bool(corr.get("healthy", True))
                alarm = corr.get("primary_alarm") or "NONE"
                c_txt = "UP" if probe.get("ctrl_icmp_ok") else "DOWN"
                e_txt = "UP" if probe.get("edge_icmp_ok") else "DOWN"

                if healthy:
                    self._set_banner("BRAIN NOC ACTIVE — NETWORK HEALTHY (Dashboard: :8000)", "#065f46")
                else:
                    self._set_banner(f"OUTAGE DETECTED: {alarm} (Click OPEN GAME DASHBOARD to solve!)", "#991b1b")

                self.root.after(
                    0,
                    lambda: self.metrics_lbl.config(
                        text=(
                            f"Controller(.20): {c_txt} | Edge(.30): {e_txt} | "
                            f"Alarm: {alarm} | Score: {sb.get('total_score', 0)} | Resolved: {sb.get('resolved_count', 0)}"
                        )
                    ),
                )
            except Exception:
                if not self._mgr.is_running:
                    self._set_banner("STATUS: STOPPED (Click START BRAIN NOC to configure & launch)", "#1e293b", "#e2e8f0")

        threading.Thread(target=fetch, daemon=True).start()
        self.root.after(1500, self._poll_loop)

    def _on_close(self) -> None:
        self._mgr.stop_server()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    BrainDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
