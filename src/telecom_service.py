"""Simulated telecom application service listening on TCP TELECOM_PORT."""

from __future__ import annotations

import socketserver
import threading


class _ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _TelecomRequestHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            self.request.sendall(b"TELECOM-NODE-OK\n")
        except OSError:
            pass


class TelecomService:
    """Thread-safe lifecycle manager for the simulated telecom TCP worker."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8080) -> None:
        self._host = host
        self._port = port
        self._lock = threading.Lock()
        self._server: _ReusableTCPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self._port

    def start(self) -> bool:
        """Start the TCP listener if not already running."""
        with self._lock:
            if self._server is not None:
                return False
            server = _ReusableTCPServer((self._host, self._port), _TelecomRequestHandler)
            thread = threading.Thread(
                target=server.serve_forever,
                name=f"telecom-service-{self._port}",
                daemon=True,
            )
            thread.start()
            self._server = server
            self._thread = thread
            return True

    def stop(self) -> bool:
        """Stop the TCP listener cleanly so port probes receive Connection Refused."""
        with self._lock:
            if self._server is None:
                return False
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None

        server.shutdown()
        server.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        return True

    def is_running(self) -> bool:
        """Return True when the telecom worker socket is actively serving."""
        with self._lock:
            return self._server is not None
