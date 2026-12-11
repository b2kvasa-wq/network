"""Protocol-Explorer-Style Desktop GUI App for Laptop 1 (Brain NOC & RAG)."""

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
    """Protocol-Explorer-themed Tkinter launcher with animated 3-laptop canvas."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NOC Brain Explorer — System 1 (Desktop App)")
        self.root.geometry("920x640")
        self.root.configure(bg="#eef2f7")
        self._mgr = BrainProcessManager(PROJECT_ROOT)
        self._opened_browser = False
        self._phase = 0.0
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._drag_last = None
        self._ctrl_up = False
        self._edge_up = False
        self._healthy = True

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._animate()
        self._poll_loop()

    def _build_ui(self) -> None:
        top = tk.Frame(self.root, bg="#ffffff", highlightbackground="#cbd5e1", highlightthickness=1)
        top.pack(fill=tk.X, padx=12, pady=(10, 6))

        tk.Label(
            top,
            text="NOC BRAIN EXPLORER — SYSTEM 1 (ASUS ROG • 192.168.1.10)",
            font=("Segoe UI", 12, "bold"),
            fg="#1d4ed8",
            bg="#ffffff",
        ).pack(side=tk.LEFT, padx=12, pady=10)

        self.stop_btn = tk.Button(
            top, text="⏹ STOP & RESTORE", font=("Segoe UI", 9, "bold"),
            bg="#dc2626", fg="white", bd=0, padx=12, pady=7, cursor="hand2", state=tk.DISABLED, command=self._on_stop,
        )
        self.stop_btn.pack(side=tk.RIGHT, padx=(4, 10), pady=8)

        self.open_btn = tk.Button(
            top, text="🌐 OPEN EXPLORER UI", font=("Segoe UI", 9, "bold"),
            bg="#1d4ed8", fg="white", bd=0, padx=12, pady=7, cursor="hand2", state=tk.DISABLED,
            command=lambda: webbrowser.open(BASE_URL),
        )
        self.open_btn.pack(side=tk.RIGHT, padx=4, pady=8)

        self.start_btn = tk.Button(
            top, text="▶ START BRAIN NOC", font=("Segoe UI", 9, "bold"),
            bg="#059669", fg="white", bd=0, padx=14, pady=7, cursor="hand2", command=self._on_start,
        )
        self.start_btn.pack(side=tk.RIGHT, padx=4, pady=8)

        self.status_banner = tk.Label(
            self.root,
            text="STATUS: STOPPED (Click ▶ START BRAIN NOC to configure static IP, RAG & Game Explorer)",
            font=("Segoe UI", 10, "bold"), fg="#0f172a", bg="#e2e8f0", pady=8,
        )
        self.status_banner.pack(fill=tk.X, padx=12, pady=4)

        self.canvas = tk.Canvas(
            self.root, height=210, bg="#f8fafc", highlightbackground="#cbd5e1", highlightthickness=1, cursor="fleur"
        )
        self.canvas.pack(fill=tk.X, padx=12, pady=4)
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom_by(1.12 if e.delta > 0 else 1 / 1.12))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)

        z_bar = tk.Frame(self.root, bg="#eef2f7")
        z_bar.pack(fill=tk.X, padx=12)
        tk.Label(z_bar, text="Canvas: Scroll to Zoom • Drag to Pan", font=("Segoe UI", 8), fg="#475569", bg="#eef2f7").pack(side=tk.LEFT)
        tk.Button(z_bar, text="Fit", font=("Segoe UI", 8, "bold"), command=self._reset_view).pack(side=tk.RIGHT, padx=2)
        tk.Button(z_bar, text="+", font=("Segoe UI", 8, "bold"), command=lambda: self._zoom_by(1.15)).pack(side=tk.RIGHT, padx=2)
        self.zoom_lbl = tk.Label(z_bar, text="100%", font=("Consolas", 8, "bold"), bg="#eef2f7", fg="#0f172a")
        self.zoom_lbl.pack(side=tk.RIGHT, padx=4)
        tk.Button(z_bar, text="−", font=("Segoe UI", 8, "bold"), command=lambda: self._zoom_by(1 / 1.15)).pack(side=tk.RIGHT, padx=2)

        self.metrics_lbl = tk.Label(
            self.root,
            text="Controller(.20): -- | Edge(.30): -- | Alarm: NONE | Score: 0 | Solved: 0",
            font=("Consolas", 10, "bold"), fg="#1e293b", bg="#ffffff",
            highlightbackground="#cbd5e1", highlightthickness=1, pady=8,
        )
        self.metrics_lbl.pack(fill=tk.X, padx=12, pady=4)

        tk.Label(
            self.root, text="BRAIN CONTROLLER SETUP & ACTIVITY TERMINAL:",
            font=("Segoe UI", 8, "bold"), fg="#475569", bg="#eef2f7", anchor="w",
        ).pack(fill=tk.X, padx=12)

        self.log_box = scrolledtext.ScrolledText(
            self.root, bg="#0f172a", fg="#a7f3d0", font=("Consolas", 9), height=11, bd=1
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=(2, 12))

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

    def _draw_iso_grid(self, c: tk.Canvas, w: int, h: int, color: str) -> None:
        cell_h = max(12.0, 22.0 * self._zoom)
        cx0, cy0 = w * 0.5 + self._pan_x, h * 0.5 + self._pan_y
        b0 = cy0 - 0.5 * cx0
        min_b, max_b = -0.5 * w - cell_h, h + cell_h
        k_start = int((min_b - b0) // cell_h) - 1
        k_end = int((max_b - b0) // cell_h) + 2
        for k in range(k_start, k_end):
            b = b0 + k * cell_h
            c.create_line(0, b, w, 0.5 * w + b, fill=color, width=1)
        c0 = cy0 + 0.5 * cx0
        min_c, max_c = -cell_h, h + 0.5 * w + cell_h
        k_start = int((min_c - c0) // cell_h) - 1
        k_end = int((max_c - c0) // cell_h) + 2
        for k in range(k_start, k_end):
            b = c0 + k * cell_h
            c.create_line(0, b, w, b - 0.5 * w, fill=color, width=1)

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
        w = max(700, c.winfo_width())
        h = max(200, c.winfo_height())

        def tr(px: float, py: float) -> tuple[float, float]:
            return (w * 0.5 + self._pan_x + (px - w * 0.5) * self._zoom,
                    h * 0.5 + self._pan_y + (py - h * 0.5) * self._zoom)

        c.configure(bg="#ffffff")
        self._draw_iso_grid(c, w, h, "#e2e8f0")

        running = self._mgr.is_running
        l12 = ("#059669" if self._ctrl_up else "#3b82f6") if running else "#94a3b8"
        l23 = ("#059669" if (self._edge_up and self._healthy) else ("#dc2626" if not self._healthy else "#3b82f6")) if running else "#94a3b8"
        if running:
            self._dash_offset = getattr(self, "_dash_offset", 0) - 2
            self._phase = (self._phase + (0.025 if self._healthy else 0.012)) % 1.0
        else:
            self._dash_offset = 0

        p1 = (w * 0.19, h * 0.65)
        p2 = (w * 0.50, h * 0.45)
        p3 = (w * 0.81, h * 0.26)
        self._draw_bidir_flow(c, tr, (p1[0] + 34, p1[1] - 12), (p2[0] - 32, p2[1] + 8), l12, running)
        self._draw_bidir_flow(c, tr, (p2[0] + 32, p2[1] - 10), (p3[0] - 30, p3[1] + 10), l23, running)

        # Laptop 1 (Brain) Isometric Blueprint Icon
        self._poly(c, tr, p1[0], p1[1], [(-26, 4), (4, -10), (28, 2), (-2, 16)], "#f8fafc", "#1e3a8a")
        self._poly(c, tr, p1[0], p1[1], [(-23, 2), (-23, -22), (7, -36), (7, -12)], "#f8fafc", "#1e3a8a")
        self._poly(c, tr, p1[0], p1[1], [(-19, -1), (-19, -19), (4, -30), (4, -12)], "#dbeafe", "#1e3a8a", 1.0)

        # Laptop 2 (Controller) Isometric Blueprint Router Icon
        c2 = "#059669" if (self._ctrl_up and self._healthy) else l23
        self._poly(c, tr, p2[0], p2[1], [(-28, -4), (0, -18), (28, -4), (0, 10)], "#f8fafc", c2, 1.8)
        self._poly(c, tr, p2[0], p2[1], [(-28, -4), (0, 10), (0, 22), (-28, 8)], "#dbeafe", c2, 1.6)
        self._poly(c, tr, p2[0], p2[1], [(0, 10), (28, -4), (28, 8), (0, 22)], "#f8fafc", c2, 1.6)
        a0, a1 = tr(p2[0] + 14, p2[1] - 11), tr(p2[0] + 14, p2[1] - 31)
        c.create_line(*a0, *a1, fill=c2, width=2)
        c.create_oval(a1[0] - 3, a1[1] - 3, a1[0] + 3, a1[1] + 3, fill="#f8fafc", outline=c2, width=1.5)

        # Laptop 3 (Edge Tower) Isometric Blueprint Server Icon
        c3 = "#059669" if (self._edge_up and self._healthy) else ("#64748b" if not self._edge_up else l23)
        self._poly(c, tr, p3[0], p3[1], [(-22, -16), (4, -29), (26, -18), (0, -5)], "#f8fafc", c3, 1.8)
        self._poly(c, tr, p3[0], p3[1], [(-22, -16), (0, -5), (0, 22), (-22, 11)], "#dbeafe", c3, 1.6)
        self._poly(c, tr, p3[0], p3[1], [(0, -5), (26, -18), (26, 9), (0, 22)], "#f8fafc", c3, 1.6)

        nodes = [
            (p1[0], p1[1] + 29, "Laptop 1: Brain NOC", "192.168.1.10 • ACTIVE", "#475569"),
            (p2[0], p2[1] + 35, "Laptop 2: Controller", f"192.168.1.20 • {'HEALTHY' if self._healthy else 'ERR'}", "#059669" if self._healthy else "#dc2626"),
            (p3[0], p3[1] + 35, "Laptop 3: Edge Tower", f"192.168.1.30 • {'OK' if self._edge_up else 'WAIT'}", "#059669" if (self._edge_up and self._healthy) else "#64748b"),
        ]
        for nx, ny, title, ip, sub_col in nodes:
            c.create_text(*tr(nx, ny), text=title, fill="#0f172a", font=("Segoe UI", max(7, int(8 * self._zoom)), "bold"))
            c.create_text(*tr(nx, ny + 12), text=ip, fill=sub_col, font=("Consolas", max(6, int(7 * self._zoom)), "bold"))

        self.root.after(45, self._animate)

    def _log(self, msg: str) -> None:
        self.root.after(0, lambda: (self.log_box.insert(tk.END, msg + "\n"), self.log_box.see(tk.END)))

    def _set_banner(self, text: str, bg: str, fg: str = "white") -> None:
        self.root.after(0, lambda: self.status_banner.config(text=text, bg=bg, fg=fg))

    def _on_start(self) -> None:
        self.start_btn.config(state=tk.DISABLED)
        self._opened_browser = False
        self._log("[START] Configuring static IP 192.168.1.10, firewall, route, and packages...")

        def worker() -> None:
            try:
                self._mgr.run_ps_script("setup_windows.ps1", self._log)
                self._log("[LAUNCH] Starting Brain NOC Explorer on http://127.0.0.1:8000 ...")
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
            self._set_banner("STATUS: STOPPED & WIFI RESTORED", "#e2e8f0", "#0f172a")

        threading.Thread(target=cleanup, daemon=True).start()

    def _poll_loop(self) -> None:
        def set_controls(running: bool) -> None:
            self.start_btn.config(state=tk.DISABLED if running else tk.NORMAL, text="✓ RUNNING" if running else "▶ START BRAIN NOC")
            self.stop_btn.config(state=tk.NORMAL if running else tk.DISABLED)
            self.open_btn.config(state=tk.NORMAL if running else tk.DISABLED)

        def fetch() -> None:
            try:
                with urllib.request.urlopen(f"{BASE_URL}/api/state", timeout=1.2) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self.root.after(0, lambda: set_controls(True))
                if self._mgr.is_running and not self._opened_browser:
                    self._opened_browser = True
                    self.root.after(0, lambda: webbrowser.open(BASE_URL))

                corr = data.get("correlation") or {}
                probe = data.get("probe") or {}
                sb = data.get("scoreboard") or {}
                self._healthy = bool(corr.get("healthy", True))
                self._ctrl_up = bool(probe.get("ctrl_icmp_ok"))
                self._edge_up = bool(probe.get("edge_icmp_ok"))
                alarm = corr.get("primary_alarm") or "NONE"

                if self._healthy:
                    self._set_banner("BRAIN NOC ACTIVE — NETWORK HEALTHY (Dashboard: http://127.0.0.1:8000)", "#059669")
                else:
                    self._set_banner(f"OUTAGE DETECTED: {alarm} (Click 🌐 OPEN EXPLORER UI to solve!)", "#dc2626")

                self.root.after(
                    0,
                    lambda: self.metrics_lbl.config(
                        text=(
                            f"Controller(.20): {'UP' if self._ctrl_up else 'DOWN'} | "
                            f"Edge(.30): {'UP' if self._edge_up else 'DOWN'} | "
                            f"Alarm: {alarm} | Score: {sb.get('total_score', 0)} | Solved: {sb.get('resolved_count', 0)}"
                        )
                    ),
                )
            except Exception:
                self._ctrl_up = False
                self._edge_up = False
                if not self._mgr.is_running:
                    self.root.after(0, lambda: set_controls(False))
                    self._set_banner("STATUS: STOPPED (Click ▶ START BRAIN NOC to configure & launch)", "#e2e8f0", "#0f172a")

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
