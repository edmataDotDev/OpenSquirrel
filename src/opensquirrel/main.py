from __future__ import annotations

import helpers.date_helper
import helpers.file_helper
import helpers.string_helper
import helpers.validation_helper

import argparse
import json
import logging
import os
import signal
import threading
import time
from typing import Optional

from .h264 import AnnexBAccessUnitFramer
from .pipeline import VideoPipeline
from .tcp import TcpVideoServer
from .transport import FrameParser, TRIGGER_INTERVAL_SECONDS, VIDEO_CHANNEL
from .usb_device import AoaUsbDevice
from .video_trigger import VideoTriggerSession

try:
    from .diagnostics import JsonStatusServer
except ModuleNotFoundError:
    JsonStatusServer = None  # type: ignore[assignment,misc]


LOG = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return default if raw is None else float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return default if raw is None else int(raw, 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenSquirrel H.264 video receiver")
    parser.add_argument("--output", choices=("tcp", "rtsp"), default=os.environ.get("OPENSQUIRREL_OUTPUT", "tcp"))
    parser.add_argument("--rtsp-host", default=os.environ.get("OPENSQUIRREL_RTSP_HOST", "0.0.0.0"))
    parser.add_argument("--rtsp-port", type=int, default=_env_int("OPENSQUIRREL_RTSP_PORT", 8554))
    parser.add_argument(
        "--video-channel",
        type=lambda value: int(value, 0),
        default=_env_int("OPENSQUIRREL_VIDEO_CHANNEL", VIDEO_CHANNEL),
    )
    parser.add_argument(
        "--trigger-interval",
        type=float,
        default=_env_float("OPENSQUIRREL_TRIGGER_INTERVAL", TRIGGER_INTERVAL_SECONDS),
    )
    parser.add_argument("--tcp-host", default=os.environ.get("OPENSQUIRREL_TCP_HOST", "0.0.0.0"))
    parser.add_argument("--tcp-port", type=int, default=_env_int("OPENSQUIRREL_TCP_PORT", 5600))
    parser.add_argument("--status-port", type=int, default=_env_int("OPENSQUIRREL_STATUS_PORT", 0))
    parser.add_argument("--log-level", default=os.environ.get("OPENSQUIRREL_LOG_LEVEL", "INFO"))
    return parser


def run(args: argparse.Namespace) -> int:
    if args.trigger_interval <= 0:
        raise ValueError("trigger interval must be positive")

    stop = threading.Event()

    def request_stop(_signum: int, _frame: Optional[object]) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    if args.output == "rtsp":
        from .rtsp import RtspVideoServer
        output = RtspVideoServer(host=args.rtsp_host, port=args.rtsp_port)
    else:
        output = TcpVideoServer(host=args.tcp_host, port=args.tcp_port)
    status: Optional[JsonStatusServer] = None
    usb: Optional[AoaUsbDevice] = None
    pipeline = VideoPipeline(
        FrameParser(),
        AnnexBAccessUnitFramer(),
        output,
        video_channel=args.video_channel,
    )
    started_at = time.monotonic()
    triggers_sent = 0
    triggers = VideoTriggerSession()

    def snapshot() -> dict[str, object]:
        return {
            "ok": True,
            "mode": "usb",
            "uptime_seconds": round(time.monotonic() - started_at, 1),
            "usb_host_enabled": bool(usb and usb.host_enabled.is_set()),
            "usb_reader_queue_drops": usb.reader_queue_drops if usb else 0,
            "transport_frames": pipeline.stats.transport_frames,
            "transport_skipped_bytes": pipeline.stats.transport_skipped_bytes,
            "transport_malformed_frames": pipeline.stats.transport_malformed_frames,
            "transport_buffered_bytes": pipeline.stats.transport_buffered_bytes,
            "video_chunks": pipeline.stats.video_chunks,
            "video_bytes": pipeline.stats.video_bytes,
            "access_units": pipeline.stats.access_units,
            "idr_access_units": pipeline.stats.idr_access_units,
            "h264_discarded_bytes": pipeline.stats.h264_discarded_bytes,
            "h264_dropped_access_units": pipeline.stats.h264_dropped_access_units,
            "output_rejections": pipeline.stats.output_rejections,
            "triggers_sent": triggers_sent,
            "output": args.output,
            "output_connected": output.connected,
            "output_waiting_for_idr": output.waiting_for_idr,
            "output_bytes_submitted": output.bytes_sent,
            "output_access_units_submitted": output.access_units_sent,
            "output_slow_client_drops": output.slow_client_drops,
        }

    try:
        output.start()
        if args.status_port and JsonStatusServer is None:
            LOG.warning("Status port requested, but the optional diagnostics module is not installed")
        elif args.status_port:
            assert JsonStatusServer is not None
            status = JsonStatusServer(snapshot, port=args.status_port)
            status.start()
        usb = AoaUsbDevice()
        usb.start()
        LOG.info("Waiting for goggles to enable the direct AOA accessory interface")

        usb_epoch = usb.connection_epoch
        next_trigger = time.monotonic()
        next_report = time.monotonic() + 10.0
        first_video_logged = False

        while not stop.is_set():
            now = time.monotonic()
            if usb.connection_epoch != usb_epoch:
                usb_epoch = usb.connection_epoch
                pipeline.reset()
                output.reset_stream()
                next_trigger = now
                LOG.info("USB session changed; cleared partial stream state and waiting for a fresh IDR")
            if now >= next_trigger:
                if usb.host_enabled.is_set():
                    if usb.write(triggers.next_packet()):
                        triggers_sent += 1
                    else:
                        LOG.warning("Trigger write incomplete; host may not be ready")
                next_trigger = now + args.trigger_interval

            chunk = usb.read(64 * 1024, timeout=0.1)

            if chunk:
                before = pipeline.stats.video_bytes
                pipeline.feed(chunk)
                if not first_video_logged and pipeline.stats.video_bytes > before:
                    first_video_logged = True
                    LOG.info("First video payload received on channel 0x%04x", args.video_channel)
            if time.monotonic() >= next_report:
                LOG.info("state %s", json.dumps(snapshot(), sort_keys=True))
                next_report = time.monotonic() + 10.0

        LOG.info("Receiver stopping: %s", json.dumps(snapshot(), sort_keys=True))
        return 0
    finally:
        if usb is not None:
            usb.close()
        if status is not None:
            status.close()
        output.close()


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return run(args)
