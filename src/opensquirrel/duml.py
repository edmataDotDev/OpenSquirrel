"""The small DUML v1 subset needed by the OpenSquirrel video handshake.

This deliberately implements framing, sequence numbers and checksums only. It
does not try to catalogue DJI command sets or decode unrelated messages.
"""
from __future__ import annotations

from dataclasses import dataclass


START_BYTE = 0x55
PROTOCOL_VERSION = 1
HEADER_SIZE = 11
CRC_SIZE = 2
MIN_PACKET_SIZE = HEADER_SIZE + CRC_SIZE
MAX_PACKET_SIZE = 0x3FF
REQUEST_ACK_AFTER_EXEC = 0x40


def crc8(data: bytes, initial: int = 0x77) -> int:
    """DJI reflected CRC-8: polynomial 0x31 (0x8c reflected)."""
    value = initial & 0xFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x8C if value & 1 else 0)
    return value & 0xFF


def crc16(data: bytes, initial: int = 0x3692) -> int:
    """DJI reflected CRC-16: polynomial 0x1021 (0x8408 reflected)."""
    value = initial & 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x8408 if value & 1 else 0)
    return value & 0xFFFF


def build_packet(
    *,
    sender: int,
    receiver: int,
    sequence: int,
    command_set: int,
    command_id: int,
    payload: bytes = b"",
    flags: int = REQUEST_ACK_AFTER_EXEC,
) -> bytes:
    """Build one unencrypted DUML v1 packet with fresh CRC-8 and CRC-16."""
    for name, value in (
        ("sender", sender),
        ("receiver", receiver),
        ("command_set", command_set),
        ("command_id", command_id),
        ("flags", flags),
    ):
        if not 0 <= value <= 0xFF:
            raise ValueError(f"{name} must fit in one byte")
    if not 0 <= sequence <= 0xFFFF:
        raise ValueError("sequence must fit in two bytes")
    packet_size = MIN_PACKET_SIZE + len(payload)
    if packet_size > MAX_PACKET_SIZE:
        raise ValueError("DUML packet exceeds the 10-bit length field")

    encoded_length = packet_size | (PROTOCOL_VERSION << 10)
    packet = bytearray(packet_size)
    packet[0] = START_BYTE
    packet[1:3] = encoded_length.to_bytes(2, "little")
    packet[3] = crc8(packet[:3])
    packet[4] = sender
    packet[5] = receiver
    packet[6:8] = sequence.to_bytes(2, "little")
    packet[8] = flags
    packet[9] = command_set
    packet[10] = command_id
    packet[HEADER_SIZE:-CRC_SIZE] = payload
    packet[-CRC_SIZE:] = crc16(packet[:-CRC_SIZE]).to_bytes(2, "little")
    return bytes(packet)


@dataclass(frozen=True)
class Packet:
    raw: bytes
    sender: int
    receiver: int
    sequence: int
    flags: int
    command_set: int
    command_id: int
    payload: bytes

    @property
    def is_response(self) -> bool:
        return bool(self.flags & 0x80)


def parse_packet(data: bytes) -> Packet:
    """Parse and validate exactly one complete DUML v1 packet."""
    if len(data) < MIN_PACKET_SIZE or data[0] != START_BYTE:
        raise ValueError("not a complete DUML v1 packet")
    encoded_length = int.from_bytes(data[1:3], "little")
    packet_size = encoded_length & 0x03FF
    version = encoded_length >> 10
    if version != PROTOCOL_VERSION:
        raise ValueError(f"unsupported DUML version {version}")
    if packet_size != len(data):
        raise ValueError(f"DUML length says {packet_size}, received {len(data)}")
    if crc8(data[:3]) != data[3]:
        raise ValueError("invalid DUML header CRC-8")
    expected_crc = int.from_bytes(data[-CRC_SIZE:], "little")
    if crc16(data[:-CRC_SIZE]) != expected_crc:
        raise ValueError("invalid DUML packet CRC-16")
    return Packet(
        raw=data,
        sender=data[4],
        receiver=data[5],
        sequence=int.from_bytes(data[6:8], "little"),
        flags=data[8],
        command_set=data[9],
        command_id=data[10],
        payload=data[HEADER_SIZE:-CRC_SIZE],
    )


class SequenceCounter:
    """A per-process DUML sequence counter with wraparound."""

    def __init__(self, initial: int) -> None:
        if not 0 <= initial <= 0xFFFF:
            raise ValueError("initial sequence must fit in two bytes")
        self._next = initial

    def take(self) -> int:
        value = self._next
        self._next = (self._next + 1) & 0xFFFF
        return value
