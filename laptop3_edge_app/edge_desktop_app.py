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


def _load_env_ips() -> tuple[str, str, str]:
    cfg: dict[str, str] = {}
    env_file = PROJECT_ROOT / "config.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return (
        cfg.get("BRAIN_IP", "192.168.1.10"),
        cfg.get("CONTROLLER_IP", "192.168.1.20"),
        cfg.get("EDGE_IP", "192.168.1.30"),
    )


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
        self._brain_ip, self._ctrl_ip, self._edge_ip = _load_env_ips()
        self._dark = False
        self._compact_layout = False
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
        self._ctrl_ok = False
        self._brain_ok = False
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
            text=f"NOC EDGE EXPLORER — SYSTEM 3 (HP VICTUS • {self._edge_ip})",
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

        # Responsive 3-Column Grid (adapts column weights & table columns on resize)
        self.body = tk.Frame(self.root)
        self.body.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)
        self.body.columnconfigure(0, weight=1, minsize=220)
        self.body.columnconfigure(1, weight=3, minsize=420)
        self.body.columnconfigure(2, weight=1, minsize=220)
        self.body.rowconfigure(0, weight=3, minsize=220)
        self.body.rowconfigure(1, weight=2, minsize=150)
        self.body.bind("<Configure>", self._on_body_resize)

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
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom_by(1.12 if e.delta > 0 else 1 / 1.12, (e.x, e.y)))
        self.canvas.bind("<Double-Button-1>", lambda _e: self._reset_view())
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
            self.pkt_tree.column(col, width=width, minwidth=30, stretch=True, anchor="w")
        self.pkt_tree.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=(0, 8))
        self.pkt_tree.bind("<Configure>", self._on_tree_resize)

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

    def _on_body_resize(self, event) -> None:
        compact = event.width < 980
        if compact != self._compact_layout:
            self._compact_layout = compact
            if compact:
                self.body.columnconfigure(0, weight=1, minsize=165)
                self.body.columnconfigure(1, weight=4, minsize=340)
                self.body.columnconfigure(2, weight=1, minsize=165)
            else:
                self.body.columnconfigure(0, weight=1, minsize=220)
                self.body.columnconfigure(1, weight=3, minsize=420)
                self.body.columnconfigure(2, weight=1, minsize=220)

    def _on_tree_resize(self, event) -> None:
        total = max(240, event.width - 6)
        ratios = (("no", 0.08), ("time", 0.17), ("state", 0.16), ("rtt", 0.15), ("loss", 0.13), ("alarm", 0.31))
        for col, r in ratios:
            self.pkt_tree.column(col, width=max(32, int(total * r)))

    def _zoom_by(self, factor: float, anchor: tuple[float, float] | None = None) -> None:
        old_zoom = self._zoom
        new_zoom = max(0.45, min(2.5, old_zoom * factor))
        if anchor is not None and new_zoom != old_zoom:
            w = max(440, self.canvas.winfo_width())
            h = max(200, self.canvas.winfo_height())
            ax, ay = anchor
            ratio = new_zoom / old_zoom
            self._pan_x = ax - w * 0.5 - (ax - w * 0.5 - self._pan_x) * ratio
            self._pan_y = ay - h * 0.5 - (ay - h * 0.5 - self._pan_y) * ratio
        self._zoom = new_zoom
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

    def _draw_iso_grid(self, c: tk.Canvas, w: int, h: int, color: str, major_color: str) -> None:
        cell_h = max(12.0, 22.0 * self._zoom)
        cx0, cy0 = w * 0.5 + self._pan_x, h * 0.5 + self._pan_y
        b0 = cy0 - 0.5 * cx0
        min_b, max_b = -0.5 * w - cell_h, h + cell_h
        k_start, k_end = int((min_b - b0) // cell_h) - 1, int((max_b - b0) // cell_h) + 2
        for k in range(k_start, k_end):
            b = b0 + k * cell_h
            is_major = (k % 4 == 0)
            c.create_line(0, b, w, 0.5 * w + b, fill=major_color if is_major else color, width=1.2 if is_major else 1)
        c0 = cy0 + 0.5 * cx0
        min_c, max_c = -cell_h, h + 0.5 * w + cell_h
        k_start, k_end = int((min_c - c0) // cell_h) - 1, int((max_c - c0) // cell_h) + 2
        for k in range(k_start, k_end):
            b = c0 + k * cell_h
            is_major = (k % 4 == 0)
            c.create_line(0, b, w, b - 0.5 * w, fill=major_color if is_major else color, width=1.2 if is_major else 1)

    def _draw_bidir_flow(self, c: tk.Canvas, tr, a: tuple[float, float], b: tuple[float, float], col: str, running: bool) -> None:
        dx, dy = b[0] - a[0], b[1] - a[1]
        dist = max(1.0, (dx * dx + dy * dy) ** 0.5)
        ox, oy = -dy / dist * 6.0, dx / dist * 6.0
        f0, f1 = tr(a[0] + ox, a[1] + oy), tr(b[0] + ox, b[1] + oy)
        r0, r1 = tr(b[0] - ox, b[1] - oy), tr(a[0] - ox, a[1] - oy)
        c.create_line(*f0, *f1, fill=col, width=2, dash=(6, 5), dashoffset=self._dash_offset, arrow=tk.LAST, arrowshape=(7, 8, 3))
        c.create_line(*r0, *r1, fill=col, width=2, dash=(6, 5), dashoffset=self._dash_offset, arrow=tk.LAST, arrowshape=(7, 8, 3))
        if running:
            px, py = tr((a[0] + ox) + self._phase * dx, (a[1] + oy) + self._phase * dy)
            rx, ry = tr((b[0] - ox) - self._phase * dx, (b[1] - oy) - self._phase * dy)
            c.create_oval(px - 3.5, py - 3.5, px + 3.5, py + 3.5, fill=col, outline="")
            c.create_oval(rx - 3.5, ry - 3.5, rx + 3.5, ry + 3.5, fill=col, outline="")

    def _poly(self, c: tk.Canvas, tr, cx: float, cy: float, pts: list[tuple[float, float]], fill: str, stroke: str, width: float = 1.6) -> None:
        flat: list[float] = []
        for dx, dy in pts:
            flat.extend(tr(cx + dx, cy + dy))
        c.create_polygon(*flat, fill=fill, outline=stroke, width=width, joinstyle=tk.ROUND)

    def _animate(self) -> None:
        c = self.canvas
        c.delete("all")
        w = max(440, c.winfo_width())
        h = max(200, c.winfo_height())
        grid_col = "#162238" if self._dark else "#e2e8f0"
        major_col = "#1e3252" if self._dark else "#cbd5e1"
        txt_col = "#e2e8f0" if self._dark else "#0f172a"
        face_bg = "#131c31" if self._dark else "#f8fafc"
        side_bg = "#1e293b" if self._dark else "#dbeafe"

        def tr(px: float, py: float) -> tuple[float, float]:
            return (w * 0.5 + self._pan_x + (px - w * 0.5) * self._zoom,
                    h * 0.5 + self._pan_y + (py - h * 0.5) * self._zoom)

        self._draw_iso_grid(c, w, h, grid_col, major_col)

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
            lanes = [(w * 0.2, f"Edge ({self._edge_ip})"), (w * 0.5, f"Controller ({self._ctrl_ip})"), (w * 0.8, f"Brain ({self._brain_ip})")]
            for lx, t in lanes:
                p0, p1 = tr(lx - 55, 28), tr(lx + 55, 52)
                c.create_rectangle(*p0, *p1, fill=face_bg, outline="#1d4ed8", width=1.5)
                c.create_text(*tr(lx, 40), text=t, fill=txt_col, font=("Segoe UI", max(7, int(8 * self._zoom)), "bold"))
                c.create_line(*tr(lx, 54), *tr(lx, h - 14), fill="#64748b", dash=(5, 4))
            c.create_line(*tr(lanes[0][0], 95), *tr(lanes[2][0], 95), fill=lcol, width=2, dash=(6, 5), dashoffset=self._dash_offset, arrow=tk.LAST)
            c.create_text(*tr(w * 0.5, 82), text=f"Upstream Ping ({self._rtt_txt}, Loss {self._loss:.0f}%)", fill=txt_col, font=("Consolas", max(7, int(8 * self._zoom))))
            c.create_line(*tr(lanes[2][0], 150), *tr(lanes[0][0], 150), fill=lcol, width=2, dash=(6, 5), dashoffset=self._dash_offset, arrow=tk.LAST)
            c.create_text(*tr(w * 0.5, 137), text=f"Edge Alarm: {self._alarm}", fill=txt_col, font=("Consolas", max(7, int(8 * self._zoom)), "bold"))
        else:
            p1 = (w * 0.20, h * 0.68)
            p2 = (w * 0.50, h * 0.49)
            p3 = (w * 0.80, h * 0.30)
            active_flow = running and self._status != "DOWN"
            self._draw_bidir_flow(c, tr, (p1[0] + 28, p1[1] - 10), (p2[0] - 32, p2[1] + 8), lcol, active_flow)
            self._draw_bidir_flow(c, tr, (p2[0] + 32, p2[1] - 10), (p3[0] - 30, p3[1] + 10), lcol, active_flow)

            # Tower #402 (Edge Server Blueprint)
            self._poly(c, tr, p1[0], p1[1], [(-20, -16), (4, -28), (24, -18), (0, -6)], face_bg, lcol, 1.8)
            self._poly(c, tr, p1[0], p1[1], [(-20, -16), (0, -6), (0, 20), (-20, 10)], side_bg, lcol, 1.6)
            self._poly(c, tr, p1[0], p1[1], [(0, -6), (24, -18), (24, 8), (0, 20)], face_bg, lcol, 1.6)

            # Controller (Transit Router Blueprint)
            c2 = "#1d4ed8" if not self._dark else "#60a5fa"
            self._poly(c, tr, p2[0], p2[1], [(-28, -4), (0, -18), (28, -4), (0, 10)], face_bg, c2, 1.8)
            self._poly(c, tr, p2[0], p2[1], [(-28, -4), (0, 10), (0, 22), (-28, 8)], side_bg, c2, 1.6)
            self._poly(c, tr, p2[0], p2[1], [(0, 10), (28, -4), (28, 8), (0, 22)], face_bg, c2, 1.6)
            a0, a1 = tr(p2[0] + 13, p2[1] - 11), tr(p2[0] + 13, p2[1] - 30)
            c.create_line(*a0, *a1, fill=c2, width=2)
            c.create_oval(a1[0] - 3, a1[1] - 3, a1[0] + 3, a1[1] + 3, fill=face_bg, outline=c2, width=1.5)

            # Brain NOC (Laptop Blueprint)
            c3 = "#059669" if self._status == "UP" else lcol
            self._poly(c, tr, p3[0], p3[1], [(-24, 4), (4, -9), (26, 2), (-2, 15)], face_bg, c3, 1.6)
            self._poly(c, tr, p3[0], p3[1], [(-21, 2), (-21, -20), (7, -33), (7, -11)], face_bg, c3, 1.6)
            self._poly(c, tr, p3[0], p3[1], [(-17, -1), (-17, -17), (4, -27), (4, -11)], side_bg, c3, 1.0)

            edge_sub = f"{self._edge_ip} • {self._alarm}" if self._alarm != "NONE" else f"{self._edge_ip} • HEALTHY"
            ctrl_sub = f"{self._ctrl_ip} • {'ONLINE' if self._ctrl_ok else 'WAITING'}"
            brain_sub = f"{self._brain_ip} • {'ONLINE' if self._brain_ok else 'WAITING'}"
            for nx, ny, title, sub, col in (
                (p1[0], p1[1] + 32, "Tower #402 (Edge)", edge_sub, lcol),
                (p2[0], p2[1] + 34, "Controller (Router)", ctrl_sub, "#059669" if self._ctrl_ok else "#64748b"),
                (p3[0], p3[1] + 29, "Brain NOC", brain_sub, "#059669" if (self._brain_ok and self._alarm == "NONE") else ("#64748b" if not self._brain_ok else c3)),
            ):
                c.create_text(*tr(nx, ny), text=title, fill=txt_col, font=("Segoe UI", max(7, int(8 * self._zoom)), "bold"))
                c.create_text(*tr(nx, ny + 12), text=sub, fill=col if "NONE" not in sub else "#64748b", font=("Consolas", max(6, int(7 * self._zoom)), "bold"))

        self.root.after(45, self._animate)

    def _log(self, msg: str) -> None:
        self.root.after(0, lambda: (self.log_box.insert(tk.END, msg + "\n"), self.log_box.see(tk.END)))

    def _set_banner(self, text: str, bg: str, fg: str = "white") -> None:
        self.root.after(0, lambda: self.status_banner.config(text=text, bg=bg, fg=fg))

    def _on_start(self) -> None:
        self.start_btn.config(state=tk.DISABLED)
        self._log(f"[START] Configuring static IP {self._edge_ip}, firewall, route, and packages...")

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
                self._ctrl_ok = bool(data.get("controller_reachable", False))
                self._brain_ok = bool(data.get("brain_reachable", False))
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
                    self._ctrl_ok = False
                    self._brain_ok = False
                    self.root.after(0, lambda: set_controls(False))
                    self._set_banner("STATUS: STOPPED (Click ▶ START EDGE TARGET to configure & run)", "#e2e8f0", "#0f172a")

        threading.Thread(target=fetch, daemon=True).start()
        self.root.after(1000, self._poll_loop)

    def _on_close(self) -> None:
        self._mgr.stop_agent()
        self.root.destroy()


def main() -> None:
    try:
        root = tk.Tk()
        EdgeDesktopApp(root)
        root.mainloop()
    except Exception as exc:
        (PROJECT_ROOT / "edge_desktop_error.log").write_text(f"{datetime.now().isoformat()} {exc}\n", encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
