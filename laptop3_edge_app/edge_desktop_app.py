"""Protocol-Explorer-Style Desktop GUI App for Laptop 3 (Edge Target — HP Victus Windows)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
from datetime import datetime
from pathlib import Path
from tkinter import scrolledtext, ttk

PROJECT_ROOT = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:9100"


class EdgeProcessManager:
    """Handles PowerShell setup, uvicorn worker lifecycle, and network reset."""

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

    def start_agent(self, log_cb) -> None:
        if self.is_running:
            log_cb("[INFO] Edge agent already running.")
            return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            [self.python_exe(), "-m", "uvicorn", "edge_agent:app", "--host", "0.0.0.0", "--port", "9100"],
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

    def stop_agent(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None


class EdgeDesktopApp:
    """Responsive Protocol-Explorer Desktop App for Laptop 3 (Edge Target Tower #402)."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NOC Edge Explorer — System 3 (Tower #402)")
        self.root.geometry("1120x700")
        self.root.minsize(880, 560)
        self._mgr = EdgeProcessManager(PROJECT_ROOT)
        self._dark = False
        self._view_mode = "NETWORK"
        self._playing = True
        self._phase = 0.0
        self._dash_offset = 0
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._drag_last = None
        self._status = "STOPPED"
        self._alarm = "NONE"
        self._rtt_txt = "--"
        self._loss = 0.0
        self._seq = 0

        self._build_ui()
        self._apply_theme()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._animate()
        self._poll_loop()

    def _build_ui(self) -> None:
        self.topbar = tk.Frame(self.root, bd=1, relief=tk.SOLID)
        self.topbar.pack(fill=tk.X, padx=8, pady=(8, 4))

        self.title_lbl = tk.Label(
            self.topbar,
            text="NOC EDGE EXPLORER — SYSTEM 3 (HP VICTUS • 192.168.1.30)",
            font=("Segoe UI", 11, "bold"),
        )
        self.title_lbl.pack(side=tk.LEFT, padx=10, pady=8)

        self.theme_btn = tk.Button(
            self.topbar, text="🌙 Dark", font=("Segoe UI", 9, "bold"),
            padx=10, pady=5, cursor="hand2", command=self._toggle_theme,
        )
        self.theme_btn.pack(side=tk.RIGHT, padx=(4, 10), pady=6)

        self.stop_btn = tk.Button(
            self.topbar, text="⏹ STOP & RESTORE WIFI", font=("Segoe UI", 9, "bold"),
            bg="#dc2626", fg="white", bd=0, padx=12, pady=6, cursor="hand2", state=tk.DISABLED, command=self._on_stop,
        )
        self.stop_btn.pack(side=tk.RIGHT, padx=4, pady=6)

        self.start_btn = tk.Button(
            self.topbar, text="▶ START EDGE TARGET", font=("Segoe UI", 9, "bold"),
            bg="#059669", fg="white", bd=0, padx=14, pady=6, cursor="hand2", command=self._on_start,
        )
        self.start_btn.pack(side=tk.RIGHT, padx=4, pady=6)

        self.status_banner = tk.Label(
            self.root,
            text="STATUS: STOPPED (Click ▶ START EDGE TARGET to configure static IP & start services)",
            font=("Segoe UI", 10, "bold"),
            pady=7,
        )
        self.status_banner.pack(fill=tk.X, padx=8, pady=2)

        # Responsive 3-Column Grid
        self.body = tk.Frame(self.root)
        self.body.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)
        self.body.columnconfigure(0, weight=1, minsize=220)
        self.body.columnconfigure(1, weight=3, minsize=420)
        self.body.columnconfigure(2, weight=1, minsize=220)
        self.body.rowconfigure(0, weight=3)
        self.body.rowconfigure(1, weight=2)

        # LEFT PANEL
        self.left_panel = tk.Frame(self.body, bd=1, relief=tk.SOLID)
        self.left_panel.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, 6))

        self.left_hdr = tk.Label(self.left_panel, text="EDGE SUBSCRIBER SERVICES", font=("Segoe UI", 9, "bold"))
        self.left_hdr.pack(anchor="w", padx=10, pady=(10, 6))

        services = [
            ("TCP :9100 — Telemetry Agent", "Serves /health & /metrics to Brain"),
            ("TCP :8080 — 5G Tower Worker", "Replies EDGE-TOWER-402-OK"),
            ("UDP :53   — Mini DNS Server", "Resolves tower01.telecom.local"),
            ("ICMP Path — Upstream Probe", "Measures cascading RTT & loss via .20"),
        ]
        self._svc_cards: list[tk.Frame] = []
        for title, desc in services:
            card = tk.Frame(self.left_panel, bd=1, relief=tk.SOLID, padx=8, pady=5)
            card.pack(fill=tk.X, padx=8, pady=4)
            tk.Label(card, text=title, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill=tk.X)
            tk.Label(card, text=desc, font=("Segoe UI", 7), anchor="w").pack(fill=tk.X)
            self._svc_cards.append(card)

        self.flow_lbl = tk.Label(
            self.left_panel,
            text="\nCASCADE WORKFLOW:\n1. Subscriber Traffic -> .20\n2. Laptop 2 Fault Impacts Wire\n3. Edge Detects RTT/Loss Spike\n4. Emits Edge Alarm to Brain",
            font=("Segoe UI", 8),
            justify=tk.LEFT,
        )
        self.flow_lbl.pack(anchor="w", padx=10, pady=8)

        # CENTER TOP: Network / Sequence Isometric Canvas
        self.center_panel = tk.Frame(self.body, bd=1, relief=tk.SOLID)
        self.center_panel.grid(row=0, column=1, sticky="nsew", pady=(0, 6))

        c_bar = tk.Frame(self.center_panel)
        c_bar.pack(fill=tk.X, padx=8, pady=6)
        self.net_btn = tk.Button(c_bar, text="NETWORK", font=("Segoe UI", 8, "bold"), padx=10, command=lambda: self._set_view("NETWORK"))
        self.seq_btn = tk.Button(c_bar, text="SEQUENCE", font=("Segoe UI", 8, "bold"), padx=10, command=lambda: self._set_view("SEQUENCE"))
        self.net_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.seq_btn.pack(side=tk.LEFT)

        tk.Button(c_bar, text="Fit", font=("Segoe UI", 8, "bold"), padx=6, command=self._reset_view).pack(side=tk.RIGHT, padx=(2, 0))
        tk.Button(c_bar, text="+", font=("Segoe UI", 8, "bold"), padx=6, command=lambda: self._zoom_by(1.15)).pack(side=tk.RIGHT, padx=2)
        self.zoom_lbl = tk.Label(c_bar, text="100%", font=("Consolas", 8, "bold"))
        self.zoom_lbl.pack(side=tk.RIGHT, padx=4)
        tk.Button(c_bar, text="−", font=("Segoe UI", 8, "bold"), padx=6, command=lambda: self._zoom_by(1 / 1.15)).pack(side=tk.RIGHT, padx=2)

        self.play_btn = tk.Button(c_bar, text="⏸ PAUSE", font=("Segoe UI", 8, "bold"), padx=8, command=self._toggle_play)
        self.play_btn.pack(side=tk.RIGHT, padx=(0, 8))

        self.canvas = tk.Canvas(self.center_panel, height=230, highlightthickness=0, cursor="fleur")
        self.canvas.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom_by(1.12 if e.delta > 0 else 1 / 1.12))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)

        # RIGHT PANEL
        self.right_panel = tk.Frame(self.body, bd=1, relief=tk.SOLID)
        self.right_panel.grid(row=0, column=2, rowspan=2, sticky="nsew", padx=(6, 0))

        self.right_hdr = tk.Label(self.right_panel, text="EDGE TELEMETRY OVERVIEW", font=("Segoe UI", 9, "bold"))
        self.right_hdr.pack(anchor="w", padx=10, pady=(10, 6))

        self.specs_lbl = tk.Label(
            self.right_panel,
            text="STATUS   : STOPPED\nALARM    : NONE\nRTT      : --\nLOSS     : --\nTCP 8080 : --\nUDP 53   : --",
            font=("Consolas", 9, "bold"),
            justify=tk.LEFT,
        )
        self.specs_lbl.pack(anchor="w", padx=10, pady=8)

        # BOTTOM: Packet Flow Table + Edge Setup & Activity Terminal
        self.bottom_panel = tk.Frame(self.body, bd=1, relief=tk.SOLID)
        self.bottom_panel.grid(row=1, column=1, sticky="nsew")
        self.bottom_panel.columnconfigure(0, weight=1)
        self.bottom_panel.columnconfigure(1, weight=1)
        self.bottom_panel.rowconfigure(1, weight=1)

        tk.Label(self.bottom_panel, text="LIVE EDGE PACKET FLOW", font=("Segoe UI", 8, "bold")).grid(row=0, column=0, sticky="w", padx=8, pady=4)
        tk.Label(self.bottom_panel, text="EDGE SETUP & ACTIVITY TERMINAL", font=("Segoe UI", 8, "bold")).grid(row=0, column=1, sticky="w", padx=8, pady=4)

        self.pkt_tree = ttk.Treeview(self.bottom_panel, columns=("no", "time", "state", "rtt", "loss", "alarm"), show="headings", height=7)
        for col, title, width in (
            ("no", "#", 32), ("time", "TIME", 64), ("state", "STATE", 62),
            ("rtt", "RTT", 56), ("loss", "LOSS", 48), ("alarm", "EDGE ALARM", 120),
        ):
            self.pkt_tree.heading(col, text=title)
            self.pkt_tree.column(col, width=width, anchor="w")
        self.pkt_tree.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=(0, 8))

        self.log_box = scrolledtext.ScrolledText(
            self.bottom_panel, bg="#0f172a", fg="#a7f3d0", font=("Consolas", 8), height=7, bd=1
        )
        self.log_box.grid(row=1, column=1, sticky="nsew", padx=(4, 8), pady=(0, 8))

    def _set_view(self, mode: str) -> None:
        self._view_mode = mode
        self._update_tab_colors()

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self.play_btn.config(text="⏸ PAUSE" if self._playing else "▶ PLAY")

    def _toggle_theme(self) -> None:
        self._dark = not self._dark
        self._apply_theme()

    def _update_tab_colors(self) -> None:
        acc = "#38bdf8" if self._dark else "#1d4ed8"
        fg = "#0f172a" if self._dark else "#ffffff"
        alt = "#090f1d" if self._dark else "#f8fafc"
        norm_fg = "#e2e8f0" if self._dark else "#0f172a"
        self.net_btn.configure(bg=acc if self._view_mode == "NETWORK" else alt, fg=fg if self._view_mode == "NETWORK" else norm_fg)
        self.seq_btn.configure(bg=acc if self._view_mode == "SEQUENCE" else alt, fg=fg if self._view_mode == "SEQUENCE" else norm_fg)

    def _apply_theme(self) -> None:
        bg = "#0b1120" if self._dark else "#eef2f7"
        panel = "#111a2e" if self._dark else "#ffffff"
        alt = "#090f1d" if self._dark else "#f8fafc"
        fg = "#e2e8f0" if self._dark else "#0f172a"
        acc = "#38bdf8" if self._dark else "#1d4ed8"

        self.root.configure(bg=bg)
        self.body.configure(bg=bg)
        for p in (self.topbar, self.left_panel, self.center_panel, self.right_panel, self.bottom_panel):
            p.configure(bg=panel)
        self.title_lbl.configure(bg=panel, fg=acc)
        self.left_hdr.configure(bg=panel, fg=acc)
        self.right_hdr.configure(bg=panel, fg=acc)
        self.flow_lbl.configure(bg=panel, fg=fg)
        self.specs_lbl.configure(bg=panel, fg=fg)
        self.canvas.configure(bg=alt)
        self.theme_btn.configure(text="☀ Light" if self._dark else "🌙 Dark", bg=alt, fg=fg)
        self.play_btn.configure(bg=alt, fg=fg)
        self.zoom_lbl.configure(bg=panel, fg=fg)
        self._update_tab_colors()
        for card in self._svc_cards:
            card.configure(bg=alt)
            for child in card.winfo_children():
                child.configure(bg=alt, fg=fg)

    def _zoom_by(self, factor: float) -> None:
        self._zoom = max(0.45, min(2.5, self._zoom * factor))
        self.zoom_lbl.config(text=f"{int(round(self._zoom * 100))}%")

    def _reset_view(self) -> None:
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self.zoom_lbl.config(text="100%")

    def _drag_start(self, event) -> None:
        self._drag_last = (event.x, event.y)

    def _drag_move(self, event) -> None:
        if self._drag_last is not None:
            self._pan_x += event.x - self._drag_last[0]
            self._pan_y += event.y - self._drag_last[1]
            self._drag_last = (event.x, event.y)

    def _animate(self) -> None:
        c = self.canvas
        c.delete("all")
        w = max(440, c.winfo_width())
        h = max(200, c.winfo_height())
        dot_col = "#1e293b" if self._dark else "#cbd5e1"
        txt_col = "#e2e8f0" if self._dark else "#0f172a"
        card_bg = "#13203b" if self._dark else "#ffffff"

        def tr(px: float, py: float) -> tuple[float, float]:
            return (w * 0.5 + self._pan_x + (px - w * 0.5) * self._zoom,
                    h * 0.5 + self._pan_y + (py - h * 0.5) * self._zoom)

        step = max(10, int(22 * self._zoom))
        ox = int(w * 0.5 + self._pan_x) % step
        oy = int(h * 0.5 + self._pan_y) % step
        for gx in range(ox, w, step):
            for gy in range(oy, h, step):
                c.create_oval(gx - 1, gy - 1, gx + 1, gy + 1, fill=dot_col, outline="")

        running = self._mgr.is_running or self._status != "STOPPED"
        if self._playing and running:
            spd = 0.012 if self._status == "SLOW" else 0.025
            self._phase = (self._phase + spd) % 1.0
            self._dash_offset = (self._dash_offset - 2) % 24
        else:
            self._dash_offset = 0

        lcol = ("#059669" if self._status == "UP" else ("#d97706" if self._status in ("SLOW", "DEGRADED") else ("#dc2626" if self._status == "DOWN" else "#3b82f6"))) if running else "#94a3b8"

        wf_txt = "WORKFLOW IDLE — Click ▶ START (Drag to pan • Scroll to zoom)" if not running else f"LIVE WORKFLOW [{self._status}]: Edge (.30) <-> Controller (.20) <-> Brain (.10)"
        c.create_text(12, 12, anchor="w", text=wf_txt, fill=lcol, font=("Consolas", 8, "bold"))

        if self._view_mode == "SEQUENCE":
            lanes = [(w * 0.2, "Edge (.30)"), (w * 0.5, "Controller (.20)"), (w * 0.8, "Brain (.10)")]
            for lx, t in lanes:
                p0, p1 = tr(lx - 55, 28), tr(lx + 55, 52)
                c.create_rectangle(*p0, *p1, fill=card_bg, outline="#1d4ed8", width=1.5)
                c.create_text(*tr(lx, 40), text=t, fill=txt_col, font=("Segoe UI", max(7, int(8 * self._zoom)), "bold"))
                c.create_line(*tr(lx, 54), *tr(lx, h - 14), fill="#64748b", dash=(5, 4))
            c.create_line(*tr(lanes[0][0], 95), *tr(lanes[2][0], 95), fill=lcol, width=2, dash=(6, 5), dashoffset=self._dash_offset)
            c.create_text(*tr(w * 0.5, 82), text=f"Upstream Ping ({self._rtt_txt}, Loss {self._loss:.0f}%)", fill=txt_col, font=("Consolas", max(7, int(8 * self._zoom))))
            c.create_line(*tr(lanes[2][0], 150), *tr(lanes[0][0], 150), fill=lcol, width=2, dash=(6, 5), dashoffset=self._dash_offset)
            c.create_text(*tr(w * 0.5, 137), text=f"Edge Alarm: {self._alarm}", fill=txt_col, font=("Consolas", max(7, int(8 * self._zoom)), "bold"))
        else:
            y = h * 0.54
            x1, x2, x3 = w * 0.18, w * 0.50, w * 0.82
            c.create_line(*tr(x1 + 66, y), *tr(x2 - 66, y), fill=lcol, width=2.5, dash=(6, 5), dashoffset=self._dash_offset)
            c.create_line(*tr(x2 + 66, y), *tr(x3 - 66, y), fill=lcol, width=2.5, dash=(6, 5), dashoffset=self._dash_offset)

            if running and self._status != "DOWN":
                px, py = tr((x1 + 66) + self._phase * ((x3 - 66) - (x1 + 66)), y)
                c.create_oval(px - 5, py - 5, px + 5, py + 5, fill=lcol, outline="")

            edge_sub = f"192.168.1.30 • {self._alarm}" if self._alarm != "NONE" else "192.168.1.30 • HEALTHY"
            for nx, title, sub, col in (
                (x1, "Tower #402 (Edge)", edge_sub, lcol),
                (x2, "Controller (Router)", "192.168.1.20 • TRANSIT", "#1d4ed8"),
                (x3, "Brain NOC", "192.168.1.10 • POLLER", "#059669" if self._status == "UP" else lcol),
            ):
                p0, p1 = tr(nx - 66, y - 30), tr(nx + 66, y + 30)
                c.create_rectangle(*p0, *p1, fill=card_bg, outline=col, width=1.8, dash=(5, 4))
                c.create_text(*tr(nx, y - 8), text=title, fill=txt_col, font=("Segoe UI", max(7, int(8 * self._zoom)), "bold"))
                c.create_text(*tr(nx, y + 11), text=sub, fill=col if "NONE" not in sub else "#64748b", font=("Consolas", max(6, int(7 * self._zoom))))

        self.root.after(45, self._animate)

    def _log(self, msg: str) -> None:
        self.root.after(0, lambda: (self.log_box.insert(tk.END, msg + "\n"), self.log_box.see(tk.END)))

    def _set_banner(self, text: str, bg: str, fg: str = "white") -> None:
        self.root.after(0, lambda: self.status_banner.config(text=text, bg=bg, fg=fg))

    def _on_start(self) -> None:
        self.start_btn.config(state=tk.DISABLED)
        self._log("[START] Configuring static IP 192.168.1.30, firewall, route, and packages...")

        def worker() -> None:
            try:
                self._mgr.run_ps_script("setup_windows.ps1", self._log)
                self._log("[LAUNCH] Starting Edge Target Agent on :9100, :8080, and :53...")
                self._mgr.start_agent(self._log)
            except Exception as exc:
                self._log(f"[ERROR] {exc}")
            finally:
                self.root.after(0, lambda: self.start_btn.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_stop(self) -> None:
        self._log("[STOP] Stopping Edge Agent and restoring DHCP Wi-Fi...")
        self._mgr.stop_agent()
        self._status = "STOPPED"

        def cleanup() -> None:
            self._mgr.run_ps_script("reset_network.ps1", self._log)
            self._set_banner("STATUS: STOPPED & WIFI RESTORED", "#e2e8f0", "#0f172a")

        threading.Thread(target=cleanup, daemon=True).start()

    def _poll_loop(self) -> None:
        def set_controls(running: bool) -> None:
            self.start_btn.config(state=tk.DISABLED if running else tk.NORMAL, text="✓ RUNNING" if running else "▶ START EDGE TARGET")
            self.stop_btn.config(state=tk.NORMAL if running else tk.DISABLED)

        def fetch() -> None:
            try:
                with urllib.request.urlopen(f"{BASE_URL}/health", timeout=1.2) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.root.after(0, lambda: set_controls(True))
                self._status = data.get("upstream_status", "UP")
                rtt = data.get("upstream_rtt_ms")
                self._rtt_txt = f"{rtt:.0f}ms" if isinstance(rtt, (int, float)) else "TIMEOUT"
                self._loss = float(data.get("upstream_loss_pct", 0.0))
                self._alarm = data.get("edge_alarm", "NONE")
                t_up = "UP" if data.get("telecom_port_up") else "DOWN"
                d_up = "UP" if data.get("dns_port_up") else "OFF"

                color = "#059669" if self._status == "UP" else ("#d97706" if self._status in ("SLOW", "DEGRADED") else "#dc2626")
                self._set_banner(f"EDGE STATUS: {self._status} | Alarm: {self._alarm}", color)

                def update_widgets() -> None:
                    self.specs_lbl.config(
                        text=f"STATUS   : {self._status}\nALARM    : {self._alarm}\nRTT      : {self._rtt_txt}\nLOSS     : {self._loss:.0f}%\nTCP 8080 : {t_up}\nUDP 53   : {d_up}"
                    )
                    if self._playing:
                        self._seq += 1
                        self.pkt_tree.insert("", 0, values=(self._seq, datetime.now().strftime("%H:%M:%S"), self._status, self._rtt_txt, f"{self._loss:.0f}%", self._alarm))
                        children = self.pkt_tree.get_children()
                        if len(children) > 25:
                            self.pkt_tree.delete(children[-1])

                self.root.after(0, update_widgets)
            except Exception:
                if not self._mgr.is_running:
                    self._status = "STOPPED"
                    self.root.after(0, lambda: set_controls(False))
                    self._set_banner("STATUS: STOPPED (Click ▶ START EDGE TARGET to configure & run)", "#e2e8f0", "#0f172a")

        threading.Thread(target=fetch, daemon=True).start()
        self.root.after(1500, self._poll_loop)

    def _on_close(self) -> None:
        self._mgr.stop_agent()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    EdgeDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
