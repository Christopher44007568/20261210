"""Ordered MQTT 5 PUBLISH property table.

The parser keeps every wire property in encounter order.  Known values are
decoded into Python objects; the original TLV bytes are retained on each
entry so callers can compare or forward the exact property table.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import MqttParseError, MqttProtocolError
from .vbi import decode_vbi


KIND_BYTE = "byte"
KIND_U16 = "u16"
KIND_U32 = "u32"
KIND_VBI = "vbi"
KIND_BINARY = "binary"
KIND_UTF8 = "utf8"
KIND_STRING_PAIR = "string_pair"


@dataclass(frozen=True, slots=True)
class PropertySpec:
    identifier: int
    name: str
    kind: str
    multiple: bool = False


# All identifiers defined by MQTT 5.0 Table 2-4.  Only PUBLISH-relevant values
# are normally present, but the complete registry also lets the parser frame
# properties in streams that contain connection/acknowledgement packets.
PROPERTY_SPECS: Mapping[int, PropertySpec] = {
    1: PropertySpec(1, "Payload Format Indicator", KIND_BYTE),
    2: PropertySpec(2, "Message Expiry Interval", KIND_U32),
    3: PropertySpec(3, "Content Type", KIND_UTF8),
    8: PropertySpec(8, "Response Topic", KIND_UTF8),
    9: PropertySpec(9, "Correlation Data", KIND_BINARY),
    11: PropertySpec(11, "Subscription Identifier", KIND_VBI, multiple=True),
    17: PropertySpec(17, "Session Expiry Interval", KIND_U32),
    18: PropertySpec(18, "Assigned Client Identifier", KIND_UTF8),
    19: PropertySpec(19, "Server Keep Alive", KIND_U16),
    21: PropertySpec(21, "Authentication Method", KIND_UTF8),
    22: PropertySpec(22, "Authentication Data", KIND_BINARY),
    23: PropertySpec(23, "Request Problem Information", KIND_BYTE),
    24: PropertySpec(24, "Will Delay Interval", KIND_U32),
    25: PropertySpec(25, "Request Response Information", KIND_BYTE),
    26: PropertySpec(26, "Response Information", KIND_UTF8),
    28: PropertySpec(28, "Server Reference", KIND_UTF8),
    31: PropertySpec(31, "Reason String", KIND_UTF8),
    33: PropertySpec(33, "Receive Maximum", KIND_U16),
    34: PropertySpec(34, "Topic Alias Maximum", KIND_U16),
    35: PropertySpec(35, "Topic Alias", KIND_U16),
    36: PropertySpec(36, "Maximum QoS", KIND_BYTE),
    37: PropertySpec(37, "Retain Available", KIND_BYTE),
    38: PropertySpec(38, "User Property", KIND_STRING_PAIR, multiple=True),
    39: PropertySpec(39, "Maximum Packet Size", KIND_U32),
    40: PropertySpec(40, "Wildcard Subscription Available", KIND_BYTE),
    41: PropertySpec(41, "Subscription Identifier Available", KIND_BYTE),
    42: PropertySpec(42, "Shared Subscription Available", KIND_BYTE),
}


@dataclass(frozen=True, slots=True)
class Property:
    """One property occurrence.

    ``value`` is ``int``, ``str``, ``bytes``, or a ``(key, value)`` tuple for
    User Property.  ``raw`` is the complete identifier-plus-value encoding.
    """

    identifier: int
    name: str
    value: Any
    raw: bytes
    offset: int

    @property
    def value_offset(self) -> int:
        return self.offset + (1 if self.identifier < 128 else len(encode_identifier(self.identifier)))

    def as_tuple(self) -> tuple[int, str, Any]:
        return (self.identifier, self.name, self.value)


class PropertyTable:
    """Ordered property collection with convenient identifier lookups."""

    __slots__ = ("entries", "_by_id")

    def __init__(self, entries: Sequence[Property] = ()) -> None:
        self.entries: tuple[Property, ...] = tuple(entries)
        by_id: dict[int, list[Property]] = {}
        for entry in self.entries:
            by_id.setdefault(entry.identifier, []).append(entry)
        self._by_id = by_id

    def __iter__(self):
        return iter(self.entries)

    def __len__(self) -> int:
        return len(self.entries)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, PropertyTable):
            return self.entries == other.entries
        if isinstance(other, Sequence):
            return tuple(self.entries) == tuple(other)
        return NotImplemented

    def __repr__(self) -> str:
        return f"PropertyTable({[entry.as_tuple() for entry in self.entries]!r})"

    def get(self, identifier: int, default: Any = None) -> Any:
        occurrences = self._by_id.get(identifier)
        return occurrences[0].value if occurrences else default

    def get_entry(self, identifier: int) -> Property | None:
        occurrences = self._by_id.get(identifier)
        return occurrences[0] if occurrences else None

    def values(self, identifier: int) -> tuple[Any, ...]:
        return tuple(entry.value for entry in self._by_id.get(identifier, ()))

    def entries_for(self, identifier: int) -> tuple[Property, ...]:
        return tuple(self._by_id.get(identifier, ()))

    @property
    def user_properties(self) -> tuple[tuple[str, str], ...]:
        return tuple(entry.value for entry in self._by_id.get(38, ()))

    @property
    def subscription_identifiers(self) -> tuple[int, ...]:
        return self.values(11)

    def as_list(self) -> list[tuple[int, str, Any]]:
        return [entry.as_tuple() for entry in self.entries]

    def to_dict(self, *, multi_as_list: bool = True) -> dict[int, Any]:
        result: dict[int, Any] = {}
        for identifier, occurrences in self._by_id.items():
            values = [entry.value for entry in occurrences]
            if multi_as_list or len(values) > 1:
                result[identifier] = values
            else:
                result[identifier] = values[0]
        return result

    @property
    def raw(self) -> bytes:
        return b"".join(entry.raw for entry in self.entries)


def encode_identifier(identifier: int) -> bytes:
    # Property identifiers are currently one byte, but keep VBI encoding for
    # completeness and tests that construct forward-compatible streams.
    if identifier <= 0x7F:
        return bytes((identifier,))
    if identifier <= 0x3FFF:
        return bytes((0x80 | (identifier & 0x7F), identifier >> 7))
    raise ValueError("property identifier is outside the current MQTT 5 range")


def _decode_utf8(mv: memoryview, start: int, end: int, base: int, field: str) -> tuple[str, int]:
    if start + 2 > end:
        raise MqttParseError("truncated UTF-8 string length", offset=base + start, field=field)
    length = (mv[start] << 8) | mv[start + 1]
    data_start = start + 2
    data_end = data_start + length
    if data_end > end:
        raise MqttParseError("UTF-8 string length exceeds enclosing property", offset=base + start, field=field)
    raw = bytes(mv[data_start:data_end])
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        bad_offset = data_start + exc.start
        raise MqttParseError("invalid UTF-8 in MQTT string", offset=base + bad_offset, field=field) from exc
    nul = text.find("\x00")
    if nul >= 0:
        raise MqttParseError("NUL character is not allowed in MQTT UTF-8 string",
                             offset=base + data_start + nul, field=field)
    return text, data_end


def _decode_binary(mv: memoryview, start: int, end: int, base: int, field: str) -> tuple[bytes, int]:
    if start + 2 > end:
        raise MqttParseError("truncated binary data length", offset=base + start, field=field)
    length = (mv[start] << 8) | mv[start + 1]
    data_start = start + 2
    data_end = data_start + length
    if data_end > end:
        raise MqttParseError("binary data length exceeds enclosing property", offset=base + start, field=field)
    return bytes(mv[data_start:data_end]), data_end


def parse_properties(
    mv: memoryview,
    start: int,
    end: int,
    *,
    base_offset: int = 0,
    strict_duplicates: bool = True,
) -> PropertyTable:
    """Parse the property bytes between ``start`` and ``end``.

    ``start`` points at the first property identifier; the Property Length
    VBI has already been consumed by the PUBLISH parser.
    """

    entries: list[Property] = []
    cursor = start
    seen: set[int] = set()

    while cursor < end:
        identifier_start = cursor
        identifier_vbi = decode_vbi(
            mv, cursor, end, base_offset=base_offset, field="property.identifier"
        )
        if identifier_vbi is None:
            raise MqttParseError("truncated property identifier",
                                 offset=base_offset + cursor, field="property.identifier")
        identifier = identifier_vbi.value
        cursor += identifier_vbi.size
        spec = PROPERTY_SPECS.get(identifier)
        name = spec.name if spec is not None else f"Unknown Property 0x{identifier:02X}"

        if spec is None:
            # The MQTT 5 identifier table is closed in this version.  Keeping
            # the exact TLV is safer than silently dropping an extension, but
            # without a type registry its value cannot be framed afterward.
            # Preserve the remainder as one opaque entry and stop this block.
            raw = bytes(mv[identifier_start:end])
            entries.append(Property(identifier, name, raw, raw, base_offset + identifier_start))
            return PropertyTable(entries)

        if strict_duplicates and not spec.multiple and identifier in seen:
            raise MqttProtocolError(
                f"property {name} (0x{identifier:02X}) appears more than once",
                offset=base_offset + identifier_start,
                field=f"property.{name.replace(' ', '_').lower()}",
                reason_code=0x81,
            )
        seen.add(identifier)

        value_start = cursor
        if spec.kind == KIND_BYTE:
            if cursor >= end:
                raise MqttParseError(f"truncated {name}", offset=base_offset + cursor, field=name)
            value = mv[cursor]
            cursor += 1
        elif spec.kind == KIND_U16:
            if cursor + 2 > end:
                raise MqttParseError(f"truncated {name}", offset=base_offset + cursor, field=name)
            value = (mv[cursor] << 8) | mv[cursor + 1]
            cursor += 2
        elif spec.kind == KIND_U32:
            if cursor + 4 > end:
                raise MqttParseError(f"truncated {name}", offset=base_offset + cursor, field=name)
            value = (
                (mv[cursor] << 24) | (mv[cursor + 1] << 16) |
                (mv[cursor + 2] << 8) | mv[cursor + 3]
            )
            cursor += 4
        elif spec.kind == KIND_VBI:
            decoded = decode_vbi(mv, cursor, end, base_offset=base_offset, field=name)
            if decoded is None:
                raise MqttParseError(f"truncated {name}", offset=base_offset + cursor, field=name)
            value = decoded.value
            cursor += decoded.size
            if identifier == 11 and value == 0:
                raise MqttProtocolError("Subscription Identifier must be non-zero",
                                         offset=base_offset + value_start, field=name, reason_code=0x82)
        elif spec.kind == KIND_BINARY:
            value, cursor = _decode_binary(mv, cursor, end, base_offset, name)
        elif spec.kind == KIND_UTF8:
            value, cursor = _decode_utf8(mv, cursor, end, base_offset, name)
        elif spec.kind == KIND_STRING_PAIR:
            key, cursor = _decode_utf8(mv, cursor, end, base_offset, f"{name}.key")
            item_value, cursor = _decode_utf8(mv, cursor, end, base_offset, f"{name}.value")
            value = (key, item_value)
        else:  # pragma: no cover - registry consistency guard
            raise MqttParseError(f"unsupported property kind {spec.kind}", offset=base_offset + cursor)

        raw = bytes(mv[identifier_start:cursor])
        entries.append(Property(identifier, name, value, raw, base_offset + identifier_start))

    if cursor != end:  # pragma: no cover - loop condition guarantees this
        raise MqttParseError("property length mismatch", offset=base_offset + cursor)
    return PropertyTable(entries)
