from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .h264 import AccessUnit, AnnexBAccessUnitFramer
from .transport import FrameParser


class AccessUnitSink(Protocol):
    def submit(self, access_unit: AccessUnit) -> bool: ...


@dataclass
class PipelineStats:
    transport_frames: int = 0
    transport_skipped_bytes: int = 0
    transport_malformed_frames: int = 0
    transport_buffered_bytes: int = 0
    video_chunks: int = 0
    video_bytes: int = 0
    access_units: int = 0
    idr_access_units: int = 0
    h264_discarded_bytes: int = 0
    h264_dropped_access_units: int = 0
    output_rejections: int = 0


class VideoPipeline:
    """Extract the video channel and submit complete Annex-B access units."""

    def __init__(
        self,
        parser: FrameParser,
        framer: AnnexBAccessUnitFramer,
        sink: AccessUnitSink,
        *,
        video_channel: int,
    ) -> None:
        self._parser = parser
        self._framer = framer
        self._sink = sink
        self._video_channel = video_channel
        self.stats = PipelineStats()

    def feed(self, data: bytes) -> int:
        emitted = 0
        for frame in self._parser.feed(data):
            self.stats.transport_frames += 1
            if frame.channel != self._video_channel:
                continue
            self.stats.video_chunks += 1
            self.stats.video_bytes += len(frame.payload)
            emitted += self._submit(self._framer.feed(frame.payload))
        self._update_parser_stats()
        return emitted

    def reset(self) -> None:
        """Drop incomplete framing state at a USB session boundary."""
        self._parser.reset()
        self._framer.reset()
        self._update_parser_stats()

    def _update_parser_stats(self) -> None:
        self.stats.transport_skipped_bytes = self._parser.skipped_bytes
        self.stats.transport_malformed_frames = self._parser.malformed_frames
        self.stats.transport_buffered_bytes = self._parser.buffered_bytes
        self.stats.h264_discarded_bytes = self._framer.discarded_bytes
        self.stats.h264_dropped_access_units = self._framer.dropped_access_units

    def _submit(self, access_units: list[AccessUnit]) -> int:
        for access_unit in access_units:
            self.stats.access_units += 1
            if access_unit.is_idr:
                self.stats.idr_access_units += 1
            if not self._sink.submit(access_unit):
                self.stats.output_rejections += 1
        return len(access_units)
