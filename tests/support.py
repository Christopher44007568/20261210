"""Shared packet builders for the standard-library test suite."""

from __future__ import annotations

from mqtt5_publish import encode_vbi


def utf8_string(value: str | bytes) -> bytes:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return len(raw).to_bytes(2, "big") + raw


def property_tlv(identifier: int, value: bytes) -> bytes:
    return bytes([identifier]) + value


def build_publish(
    topic: str | bytes = "iot/test",
    payload: bytes = b"payload",
    *,
    qos: int = 0,
    retain: bool = False,
    dup: bool = False,
    packet_identifier: int = 1,
    topic_alias: int | None = None,
    properties: bytes = b"",
    fixed_flags: int | None = None,
    remaining_length_override: int | None = None,
) -> bytes:
    topic_bytes = topic.encode("utf-8") if isinstance(topic, str) else topic
    variable_header = len(topic_bytes).to_bytes(2, "big") + topic_bytes
    if qos > 0:
        variable_header += packet_identifier.to_bytes(2, "big")

    property_block = bytearray(properties)
    if topic_alias is not None:
        property_block += bytes([0x23]) + topic_alias.to_bytes(2, "big")
    variable_header += encode_vbi(len(property_block)) + property_block
    variable_header += payload

    flags = fixed_flags
    if flags is None:
        flags = (0x08 if dup else 0) | ((qos & 0x03) << 1) | (0x01 if retain else 0)
    first_byte = 0x30 | (flags & 0x0F)
    remaining = len(variable_header) if remaining_length_override is None else remaining_length_override
    return bytes([first_byte]) + encode_vbi(remaining) + variable_header


def fragment_bytes(data: bytes, sizes: list[int] | int):
    if isinstance(sizes, int):
        sizes = [sizes]
    if len(sizes) == 1 and sizes[0] == 1:
        return [bytes([byte]) for byte in data]
    chunks = []
    position = 0
    index = 0
    while position < len(data):
        size = sizes[index % len(sizes)]
        chunks.append(data[position:position + size])
        position += size
        index += 1
    return chunks
