from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AccessUnit:
    data: bytes
    is_idr: bool
    has_sps: bool
    has_pps: bool

    @property
    def is_random_access(self) -> bool:
        return self.is_idr and self.has_sps and self.has_pps


class AnnexBAccessUnitFramer:
    """Turn arbitrary Annex-B chunks into complete H.264 access units."""

    _VCL_TYPES = frozenset((1, 2, 5))

    def __init__(self, *, max_buffer: int = 2 * 1024 * 1024, max_access_unit: int = 2 * 1024 * 1024) -> None:
        self._max_buffer = max_buffer
        self._max_access_unit = max_access_unit
        self._buffer = bytearray()
        self._current: list[bytes] = []
        self._current_types: list[int] = []
        self._current_bytes = 0
        self._current_has_vcl = False
        self._sps: bytes | None = None
        self._pps: bytes | None = None
        self.discarded_bytes = 0
        self.dropped_access_units = 0

    def feed(self, chunk: bytes) -> list[AccessUnit]:
        if not chunk:
            return []
        self._buffer.extend(chunk)
        self._enforce_buffer_limit()

        output: list[AccessUnit] = []
        while True:
            first = _find_start_code(self._buffer)
            if first < 0:
                self._discard_junk_prefix()
                break
            if first:
                self.discarded_bytes += first
                del self._buffer[:first]

            start_size = _start_code_size(self._buffer)
            following = _find_start_code(self._buffer, start_size)
            if following < 0:
                break

            nal = bytes(self._buffer[:following])
            del self._buffer[:following]
            self._consume_nal(nal, output)

        return output

    def reset(self) -> None:
        """Discard partial data and parameter sets from the previous USB session."""
        self._buffer.clear()
        self._clear_current()
        self._sps = None
        self._pps = None

    def _consume_nal(self, nal: bytes, output: list[AccessUnit]) -> None:
        nal_type = _nal_type(nal)
        if nal_type < 0:
            return

        if nal_type in (7, 8) and self._current_has_vcl:
            self._append_emitted(output)
        elif nal_type == 9 and self._current_has_vcl:  # access-unit delimiter
            self._append_emitted(output)

        if nal_type == 7:
            self._sps = nal
        elif nal_type == 8:
            self._pps = nal

        is_vcl = nal_type in self._VCL_TYPES
        if is_vcl and _first_mb_is_zero(nal):
            if self._current_has_vcl:
                self._append_emitted(output)
            if nal_type == 5:
                self._put_cached_parameter_sets_first()

        self._current.append(nal)
        self._current_types.append(nal_type)
        self._current_bytes += len(nal)
        self._current_has_vcl = self._current_has_vcl or is_vcl

        if self._current_bytes > self._max_access_unit:
            self.dropped_access_units += 1
            self._clear_current()

    def _put_cached_parameter_sets_first(self) -> None:
        if self._sps is None or self._pps is None:
            return
        if 7 in self._current_types and 8 in self._current_types:
            return

        kept = [
            (nal, nal_type)
            for nal, nal_type in zip(self._current, self._current_types)
            if nal_type not in (7, 8)
        ]
        self._current = [self._sps, self._pps, *(nal for nal, _ in kept)]
        self._current_types = [7, 8, *(nal_type for _, nal_type in kept)]
        self._current_bytes = sum(map(len, self._current))

    def _append_emitted(self, output: list[AccessUnit]) -> None:
        access_unit = self._emit_current()
        if access_unit is not None:
            output.append(access_unit)

    def _emit_current(self) -> AccessUnit | None:
        if not self._current_has_vcl:
            return None
        access_unit = AccessUnit(
            data=b"".join(self._current),
            is_idr=5 in self._current_types,
            has_sps=7 in self._current_types,
            has_pps=8 in self._current_types,
        )
        self._clear_current()
        return access_unit

    def _clear_current(self) -> None:
        self._current.clear()
        self._current_types.clear()
        self._current_bytes = 0
        self._current_has_vcl = False

    def _enforce_buffer_limit(self) -> None:
        if len(self._buffer) <= self._max_buffer:
            return
        keep = min(4, len(self._buffer))
        self.discarded_bytes += len(self._buffer) - keep
        del self._buffer[:-keep]
        self.dropped_access_units += 1
        self._clear_current()

    def _discard_junk_prefix(self) -> None:
        keep = min(3, len(self._buffer))
        self.discarded_bytes += len(self._buffer) - keep
        if len(self._buffer) > keep:
            del self._buffer[:-keep]


def _find_start_code(data: bytes | bytearray, start: int = 0) -> int:
    three = data.find(b"\x00\x00\x01", start)
    four = data.find(b"\x00\x00\x00\x01", start)
    if three < 0:
        return four
    if four < 0:
        return three
    return min(three, four)


def _start_code_size(nal: bytes | bytearray) -> int:
    if nal[:3] == b"\x00\x00\x01":
        return 3
    if nal[:4] == b"\x00\x00\x00\x01":
        return 4
    return 0


def _nal_type(nal: bytes) -> int:
    start_size = _start_code_size(nal)
    if not start_size or len(nal) <= start_size:
        return -1
    return nal[start_size] & 0x1F


def _first_mb_is_zero(nal: bytes) -> bool:
    start_size = _start_code_size(nal)
    if not start_size or len(nal) <= start_size + 1:
        return False
    rbsp = _remove_emulation_prevention(nal[start_size + 1 :])
    return _BitReader(rbsp).read_ue() == 0


def _remove_emulation_prevention(data: bytes) -> bytes:
    return data.replace(b"\x00\x00\x03", b"\x00\x00")


class _BitReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._bit = 0

    def read_bit(self) -> int | None:
        if self._bit >= len(self._data) * 8:
            return None
        value = (self._data[self._bit // 8] >> (7 - self._bit % 8)) & 1
        self._bit += 1
        return value

    def read_ue(self) -> int | None:
        leading_zeroes = 0
        while True:
            bit = self.read_bit()
            if bit is None:
                return None
            if bit == 1:
                break
            leading_zeroes += 1
            if leading_zeroes > 31:
                return None
        suffix = 0
        for _ in range(leading_zeroes):
            bit = self.read_bit()
            if bit is None:
                return None
            suffix = (suffix << 1) | bit
        return (1 << leading_zeroes) - 1 + suffix
