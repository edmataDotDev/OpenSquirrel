from __future__ import annotations

import json
import logging
import socket
import threading
from collections.abc import Callable, Mapping
from typing import Any, Optional


LOG = logging.getLogger(__name__)


class JsonStatusServer:
    """Optional one-snapshot-per-connection status endpoint."""

    def __init__(
        self,
        snapshot: Callable[[], Mapping[str, Any]],
        *,
        host: str = "0.0.0.0",
        port: int = 5601,
    ) -> None:
        self._snapshot = snapshot
        self._host = host
        self._port = port
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._listener: Optional[socket.socket] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self._host, self._port))
        listener.listen(4)
        listener.settimeout(0.25)
        self._listener = listener
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="status-server", daemon=True)
        self._thread.start()
        LOG.info("Status server listening on %s:%d", self._host, self._port)

    def close(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._thread = None
        self._listener = None

    def _run(self) -> None:
        while not self._stop.is_set():
            listener = self._listener
            if listener is None:
                return
            try:
                client, _ = listener.accept()
            except (socket.timeout, OSError):
                continue
            with client:
                try:
                    payload = json.dumps(self._snapshot(), sort_keys=True).encode("utf-8") + b"\n"
                    client.sendall(payload)
                except (OSError, TypeError, ValueError):
                    LOG.exception("Could not serve status snapshot")
