from __future__ import annotations

import logging
import queue
import select
import socket
import threading
from typing import Optional

from .h264 import AccessUnit


LOG = logging.getLogger(__name__)


def _clear(work: queue.Queue[bytes]) -> None:
    while True:
        try:
            work.get_nowait()
        except queue.Empty:
            return


class TcpVideoServer:
    """Serve one Annex-B client, beginning each connection at a clean IDR."""

    def __init__(self, *, host: str = "0.0.0.0", port: int = 5600, queue_access_units: int = 120) -> None:
        self._host = host
        self._port = port
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=queue_access_units)
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._waiting_for_idr = threading.Event()
        self._drop_client = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._listener: Optional[socket.socket] = None
        self._client: Optional[socket.socket] = None
        self._client_lock = threading.Lock()
        self.bytes_sent = 0
        self.access_units_sent = 0
        self.clients_accepted = 0
        self.units_dropped_until_idr = 0
        self.slow_client_drops = 0

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def waiting_for_idr(self) -> bool:
        return self._waiting_for_idr.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self._host, self._port))
        listener.listen(1)
        listener.settimeout(0.2)
        self._listener = listener
        bound_port = int(listener.getsockname()[1])
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tcp-video", daemon=True)
        self._thread.start()
        LOG.info("H.264 TCP server listening on %s:%d", self._host, bound_port)

    def submit(self, access_unit: AccessUnit) -> bool:
        if not self._connected.is_set():
            return True
        if self._waiting_for_idr.is_set():
            if not access_unit.is_random_access:
                self.units_dropped_until_idr += 1
                return True
            self._waiting_for_idr.clear()
            LOG.info("Starting TCP stream at IDR with SPS/PPS")
        try:
            self._queue.put_nowait(access_unit.data)
            return True
        except queue.Full:
            self.slow_client_drops += 1
            self._drop_client.set()
            return False

    def reset_stream(self) -> None:
        """Keep the client connected but resume only at the next clean IDR."""
        _clear(self._queue)
        if self._connected.is_set():
            self._waiting_for_idr.set()

    def close(self) -> None:
        self._stop.set()
        self._drop_client.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        self._close_client()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None
        self._listener = None
        _clear(self._queue)

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._client_lock:
                client = self._client
            if client is None:
                self._accept_one()
                continue
            if self._client_has_closed(client):
                LOG.info("TCP client disconnected")
                self._close_client()
                continue
            if self._drop_client.is_set():
                LOG.warning("Disconnecting slow TCP client")
                self._close_client()
                continue
            try:
                payload = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                client.sendall(payload)
                self.bytes_sent += len(payload)
                self.access_units_sent += 1
            except (OSError, TimeoutError):
                LOG.info("TCP client disconnected")
                self._close_client()

    def _accept_one(self) -> None:
        assert self._listener is not None
        try:
            client, address = self._listener.accept()
        except (socket.timeout, OSError):
            return
        client.settimeout(2.0)
        with self._client_lock:
            self._client = client
        self.clients_accepted += 1
        self._drop_client.clear()
        _clear(self._queue)
        self._waiting_for_idr.set()
        self._connected.set()
        LOG.info("TCP client connected from %s:%s; waiting for IDR", *address[:2])

    @staticmethod
    def _client_has_closed(client: socket.socket) -> bool:
        try:
            readable, _, exceptional = select.select([client], [], [client], 0.0)
            if exceptional:
                return True
            return bool(readable) and client.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _close_client(self) -> None:
        with self._client_lock:
            client = self._client
            self._client = None
        self._connected.clear()
        self._waiting_for_idr.set()
        self._drop_client.clear()
        _clear(self._queue)
        if client is None:
            return
        try:
            client.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            client.close()
        except OSError:
            pass
