"""Construct the DUML message used for mobile live view."""
from __future__ import annotations

import secrets

from .duml import SequenceCounter, build_packet
from .transport import CONTROL_CHANNEL, wrap_frame


_DEVICE_NAME = b"SQUIRREL"


def _registration_payload() -> bytes:
    """Build the recorded V1 registration layout with our device name."""
    if len(_DEVICE_NAME) > 8:
        raise ValueError("device name must fit the eight-byte registration field")
    return (
        bytes.fromhex("17 00")  # V1 device registration
        + bytes.fromhex("00 23 00")  # add, type 3/subtype 2, reserved
        + _DEVICE_NAME.ljust(8, b"\x00")
        + b"\x02"  # recorded host ID
    )


class VideoTriggerSession:
    """Generate the 1 Hz app registration with live DUML sequences."""

    def __init__(self, *, sequence: int | None = None) -> None:
        self._sequences = SequenceCounter(secrets.randbelow(0x10000) if sequence is None else sequence)

    def next_packet(self) -> bytes:
        request = build_packet(
            sender=0x02,
            receiver=0x3C,
            sequence=self._sequences.take(),
            command_set=0x00,
            command_id=0x88,
            payload=_registration_payload(),
        )
        return wrap_frame(CONTROL_CHANNEL, request)
