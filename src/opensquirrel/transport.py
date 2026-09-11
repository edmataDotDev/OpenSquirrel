from __future__ import annotations

from dataclasses import dataclass


MAGIC = b"\x55\xcc"
HEADER_SIZE = 8
CONTROL_CHANNEL = 0x5749
VIDEO_CHANNEL = 0x574A
TRIGGER_INTERVAL_SECONDS = 1.0


def wrap_frame(channel: int, payload: bytes) -> bytes:
    """Wrap a payload for one DJI LogicLink channel (no wrapper checksum)."""
    if not 0 <= channel <= 0xFFFF:
        raise ValueError("channel must fit in two bytes")
    if len(payload) > 0xFFFFFFFF:
        raise ValueError("LogicLink payload exceeds its 32-bit length field")
    return (
        MAGIC
        + channel.to_bytes(2, "little")
        + len(payload).to_bytes(4, "little")
        + payload
    )


@dataclass(frozen=True)
class Frame:
    channel: int
    payload: bytes


class FrameParser:
    """Incrementally parse the observed eight-byte DJI 55 CC envelope."""

    def __init__(self, *, max_payload: int = 2 * 1024 * 1024, max_buffer: int = 2 * 1024 * 1024 + HEADER_SIZE) -> None:
        if max_payload < 0 or max_payload > 0xFFFFFFFF:
            raise ValueError("max_payload must fit the LogicLink 32-bit length field")
        if max_buffer < HEADER_SIZE + max_payload:
            raise ValueError("max_buffer must fit one maximum-sized frame")
        self._max_payload = max_payload
        self._max_buffer = max_buffer
        self._buffer = bytearray()
        self.skipped_bytes = 0
        self.malformed_frames = 0

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, data: bytes | bytearray | memoryview) -> list[Frame]:
        if data:
            self._buffer.extend(data)
        if len(self._buffer) > self._max_buffer:
            overflow = len(self._buffer) - self._max_buffer
            del self._buffer[:overflow]
            self.skipped_bytes += overflow

        frames: list[Frame] = []
        while True:
            marker = self._buffer.find(MAGIC)
            if marker < 0:
                keep = 1 if self._buffer.endswith(MAGIC[:1]) else 0
                drop = len(self._buffer) - keep
                if drop:
                    del self._buffer[:drop]
                    self.skipped_bytes += drop
                break

            if marker:
                del self._buffer[:marker]
                self.skipped_bytes += marker

            if len(self._buffer) < HEADER_SIZE:
                break

            payload_length = int.from_bytes(self._buffer[4:8], "little")
            if payload_length > self._max_payload:
                self.malformed_frames += 1
                del self._buffer[0]
                self.skipped_bytes += 1
                continue

            total = HEADER_SIZE + payload_length
            if len(self._buffer) < total:
                break

            channel = int.from_bytes(self._buffer[2:4], "little")
            payload = bytes(self._buffer[HEADER_SIZE:total])
            del self._buffer[:total]
            frames.append(Frame(channel=channel, payload=payload))

        return frames
