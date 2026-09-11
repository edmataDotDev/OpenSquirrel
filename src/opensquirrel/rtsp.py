"""Optional RTSP output; the USB/parser path remains independent of GStreamer."""
from __future__ import annotations

import logging
import threading
import time

from .h264 import AccessUnit

LOG = logging.getLogger(__name__)
MAX_QUEUED_BYTES = 2 * 1024 * 1024


class RtspVideoServer:
    """One viewer, H.264 passthrough, RTP interleaved over RTSP/TCP."""

    def __init__(self, *, host: str = "0.0.0.0", port: int = 8554) -> None:
        try:
            import gi
            gi.require_version("Gst", "1.0")
            gi.require_version("GstRtsp", "1.0")
            gi.require_version("GstRtspServer", "1.0")
            from gi.repository import GLib, Gst, GstRtsp, GstRtspServer
        except (ImportError, ValueError) as exc:
            raise RuntimeError("RTSP requires the distro GStreamer packages; run setup/install.sh") from exc
        Gst.init(None)
        for name in ("appsrc", "h264parse", "rtph264pay"):
            if Gst.ElementFactory.find(name) is None:
                raise RuntimeError(f"Required GStreamer element missing: {name}")
        self._glib, self._gst = GLib, Gst
        self._host, self._port = host, port
        self._lock = threading.RLock()
        self._source = None
        self._client = None
        self._origin = None
        self._waiting = True
        self._discontinuity = True
        self._thread = None
        self._source_id = 0
        self._loop = GLib.MainLoop()
        self._server = GstRtspServer.RTSPServer.new()
        self._server.set_address(host)
        self._server.set_service(str(port))
        self._server.connect("client-connected", self._client_connected)
        factory = GstRtspServer.RTSPMediaFactory.new()
        factory.set_launch(
            '( appsrc name=video is-live=true format=time block=false '
            f'max-bytes={MAX_QUEUED_BYTES} '
            'caps="video/x-h264,stream-format=(string)byte-stream,alignment=(string)au" '
            '! h264parse ! rtph264pay name=pay0 pt=96 config-interval=-1 )'
        )
        factory.set_shared(True)
        factory.set_protocols(GstRtsp.RTSPLowerTrans.TCP)
        factory.connect("media-configure", self._configure_media)
        self._server.get_mount_points().add_factory("/video", factory)
        self.access_units_sent = 0
        self.bytes_sent = 0
        self.slow_client_drops = 0

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._client is not None

    @property
    def waiting_for_idr(self) -> bool:
        with self._lock:
            return self._waiting

    def start(self) -> None:
        if self._thread is not None:
            return
        self._source_id = self._server.attach(None)
        if not self._source_id:
            raise RuntimeError(f"Could not listen for RTSP on {self._host}:{self._port}")
        self._thread = threading.Thread(target=self._loop.run, name="rtsp", daemon=True)
        self._thread.start()
        LOG.info("RTSP listening at rtsp://%s:%d/video (one viewer, TCP transport)", self._host, self._port)

    def _client_connected(self, _server, client) -> None:
        # Let backpressure reach appsrc, whose byte budget disconnects slow readers.
        client.set_property("drop-backlog", False)
        with self._lock:
            if self._client is not None:
                self._glib.idle_add(self._close_rtsp_client, client)
                return
            self._client = client
        client.connect("closed", self._client_closed)

    @staticmethod
    def _close_rtsp_client(client) -> bool:
        client.close()
        return False

    def _client_closed(self, client) -> None:
        with self._lock:
            if self._client == client:
                self._client = None

    def _configure_media(self, _factory, media) -> None:
        source = media.get_element().get_by_name("video")
        with self._lock:
            self._source = source
            self._origin = None
            self._waiting = True
            self._discontinuity = True
        media.connect("unprepared", self._unprepared, source)

    def _unprepared(self, _media, source) -> None:
        with self._lock:
            if self._source == source:
                self._source = None
                self._waiting = True

    def submit(self, access_unit: AccessUnit) -> bool:
        with self._lock:
            source = self._source
            if source is None:
                return True
            if source.get_property("current-level-bytes") + len(access_unit.data) > MAX_QUEUED_BYTES:
                self.slow_client_drops += 1
                self._waiting = True
                self._source = None
                if self._client is not None:
                    self._glib.idle_add(self._close_rtsp_client, self._client)
                return False
            if self._waiting and not access_unit.is_random_access:
                return True
            self._waiting = False
            now = time.monotonic_ns()
            if self._origin is None:
                self._origin = now
            buffer = self._gst.Buffer.new_allocate(None, len(access_unit.data), None)
            buffer.fill(0, access_unit.data)
            # Timestamp at arrival: avoids imposing a guessed frame rate on RTP.
            buffer.pts = buffer.dts = now - self._origin
            if self._discontinuity:
                buffer.set_flags(self._gst.BufferFlags.DISCONT)
                self._discontinuity = False
            if not access_unit.is_idr:
                buffer.set_flags(self._gst.BufferFlags.DELTA_UNIT)
            result = source.emit("push-buffer", buffer)
            if result != self._gst.FlowReturn.OK:
                self._waiting = True
                return False
            self.bytes_sent += len(access_unit.data)
            self.access_units_sent += 1
            return True

    def reset_stream(self) -> None:
        # Close the session so queued pictures and old SPS/PPS cannot cross USB sessions.
        # The viewer reconnects after the goggles return.
        with self._lock:
            self._source = None
            self._waiting = True
            if self._client is not None:
                self._glib.idle_add(self._close_rtsp_client, self._client)

    def close(self) -> None:
        with self._lock:
            client = self._client
            self._source = None
        if client is not None:
            client.close()
        if self._source_id:
            self._glib.source_remove(self._source_id)
            self._source_id = 0
        self._loop.quit()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
