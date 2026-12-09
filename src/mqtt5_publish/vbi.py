"""MQTT Variable Byte Integer encoding/decoding."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import MqttParseError

MAX_VBI = 268_435_455


@dataclass(frozen=True, slots=True)
class Vbi:
    value: int
    size: int


def encode_vbi(value: int) -> bytes:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("VBI value must be an integer")
    if not 0 <= value <= MAX_VBI:
        raise ValueError(f"VBI value out of range: {value}")
    out = bytearray()
    while True:
        digit = value & 0x7F
        value >>= 7
        if value:
            out.append(digit | 0x80)
        else:
            out.append(digit)
            return bytes(out)


def decode_vbi(
    buffer: memoryview | bytes | bytearray,
    position: int = 0,
    end: int | None = None,
    *,
    base_offset: int = 0,
    field: str = "Variable Byte Integer",
    canonical: bool = True,
) -> Vbi | None:
    """Decode one VBI.

    Returns ``None`` when the available bytes end while a continuation bit is
    still set.  A five-byte or non-canonical encoding is a hard parse error.
    """

    if end is None:
        end = len(buffer)
    start = position
    value = 0

    for size in range(1, 5):
        if position >= end:
            return None
        byte = buffer[position]
        position += 1
        value |= (byte & 0x7F) << (7 * (size - 1))
        if not (byte & 0x80):
            if canonical:
                minimum = (0, 128, 16_384, 2_097_152)[size - 1]
                if value < minimum:
                    raise MqttParseError(
                        f"{field} uses a non-minimal Variable Byte Integer encoding",
                        offset=base_offset + start,
                        field=field,
                    )
            return Vbi(value, size)

    raise MqttParseError(
        f"{field} is longer than four Variable Byte Integer bytes",
        offset=base_offset + start,
        field=field,
    )
