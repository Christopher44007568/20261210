"""Fragment-safe streaming parser for MQTT 5 PUBLISH packets."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .errors import MqttParseError, MqttProtocolError, TopicAliasInvalidError
from .model import PublishMessage
from .properties import PropertyTable, parse_properties
from .vbi import decode_vbi

PUBLISH_TYPE = 0x30
MAX_ALIAS = 65_535


class PublishStreamParser:
    """Incremental PUBLISH parser with bounded parser-owned buffering.

    ``feed()`` accepts arbitrary byte chunks, including one byte at a time.
    It returns only packets whose complete declared wire length is available.
    A declared Remaining Length is compared with received bytes but never used
    to allocate a buffer.

    Absolute offsets are measured in the concatenated input stream, so parsing
    the same bytes in many fragments produces the same error offset as parsing
    them in one call.
    """

    def __init__(
        self,
        *,
        topic_alias_maximum: int = MAX_ALIAS,
        strict_duplicate_properties: bool = True,
        validate_topic_wildcards: bool = False,
        validate_packet_identifier: bool = True,
    ) -> None:
        if not isinstance(topic_alias_maximum, int) or isinstance(topic_alias_maximum, bool):
            raise TypeError("topic_alias_maximum must be an integer")
        if not 0 <= topic_alias_maximum <= MAX_ALIAS:
            raise ValueError("topic_alias_maximum must be in [0, 65535]")
        self._alias_maximum = topic_alias_maximum
        self._aliases: dict[int, str] = {}
        self._buffer = bytearray()
        self._buffer_base = 0
        self._total_fed = 0
        self._sequence = 0
        self._failed: MqttParseError | None = None
        self.strict_duplicate_properties = strict_duplicate_properties
        self.validate_topic_wildcards = validate_topic_wildcards
        self.validate_packet_identifier = validate_packet_identifier

    @property
    def topic_alias_maximum(self) -> int:
        return self._alias_maximum

    @property
    def alias_bindings(self) -> dict[int, str]:
        return dict(self._aliases)

    @property
    def sequence(self) -> int:
        return self._sequence

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    @property
    def total_fed(self) -> int:
        return self._total_fed

    @property
    def failed(self) -> MqttParseError | None:
        return self._failed

    def set_topic_alias_maximum(self, value: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("topic_alias_maximum must be an integer")
        if not 0 <= value <= MAX_ALIAS:
            raise ValueError("topic_alias_maximum must be in [0, 65535]")
        self._alias_maximum = value

    def bind_topic_alias(self, alias: int, topic: str) -> None:
        """Manually seed a connection alias binding (mainly for tests/session setup)."""
        if not 1 <= alias <= MAX_ALIAS:
            raise ValueError("topic alias must be in [1, 65535]")
        self._aliases[alias] = topic

    def reset_connection(self) -> None:
        """Clear all per-connection state, including alias bindings."""
        self._aliases.clear()
        self._buffer.clear()
        self._buffer_base = 0
        self._total_fed = 0
        self._sequence = 0
        self._failed = None

    def feed(self, data: bytes | bytearray | memoryview) -> list[PublishMessage]:
        """Feed one transport chunk and return all newly complete PUBLISH messages."""
        if self._failed is not None:
            raise self._failed
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes, bytearray, or memoryview")
        if len(data) == 0:
            return []

        chunk_base = self._total_fed
        self._total_fed += len(data)

        if self._buffer:
            self._buffer.extend(data)
            buffer: memoryview | bytearray = self._buffer
            base = self._buffer_base
            try:
                messages, consumed = self._parse_available(buffer, base)
            except MqttParseError as error:
                self._failed = error
                raise
            if consumed:
                del self._buffer[:consumed]
                self._buffer_base += consumed
            return messages

        view = memoryview(data)
        try:
            messages, consumed = self._parse_available(view, chunk_base)
        except MqttParseError as error:
            self._failed = error
            raise
        if consumed < len(view):
            self._buffer.extend(view[consumed:])
            self._buffer_base = chunk_base + consumed
        else:
            self._buffer_base = self._total_fed
        return messages

    def feed_chunks(self, chunks: Iterable[bytes | bytearray | memoryview]) -> list[PublishMessage]:
        messages: list[PublishMessage] = []
        for chunk in chunks:
            messages.extend(self.feed(chunk))
        return messages

    def eof(self) -> None:
        """Raise if the stream ended in the middle of a packet or field."""
        if self._failed is not None:
            raise self._failed
        if self._buffer:
            raise MqttParseError(
                "stream ended before the complete PUBLISH packet was received",
                offset=self._buffer_base + len(self._buffer),
                field="packet",
                reason_code=0x81,
            )

    def parse_all(self, data: bytes | bytearray | memoryview) -> list[PublishMessage]:
        """Convenience one-shot parse; equivalent to one ``feed`` followed by ``eof``."""
        messages = self.feed(data)
        self.eof()
        return messages

    def _parse_available(
        self, buffer: memoryview | bytearray, base_offset: int
    ) -> tuple[list[PublishMessage], int]:
        messages: list[PublishMessage] = []
        cursor = 0
        size = len(buffer)

        while cursor < size:
            packet_start = cursor
            if cursor + 1 > size:
                break
            fixed_byte = buffer[cursor]
            if (fixed_byte & 0xF0) != PUBLISH_TYPE:
                raise MqttParseError(
                    f"expected PUBLISH packet type 3, got type {fixed_byte >> 4}",
                    offset=base_offset + cursor,
                    field="fixed_header.packet_type",
                )
            flags = fixed_byte & 0x0F
            qos = (flags >> 1) & 0x03
            if qos == 3:
                raise MqttParseError(
                    "PUBLISH QoS level 3 is reserved",
                    offset=base_offset + cursor,
                    field="fixed_header.qos",
                )

            remaining_vbi = decode_vbi(
                buffer,
                cursor + 1,
                size,
                base_offset=base_offset,
                field="remaining_length",
            )
            if remaining_vbi is None:
                break
            remaining_length = remaining_vbi.value
            fixed_header_length = 1 + remaining_vbi.size
            packet_end = packet_start + fixed_header_length + remaining_length
            if packet_end > size:
                # Wait for more transport bytes.  No allocation is based on RL.
                break

            message = self._parse_publish(
                buffer,
                packet_start,
                packet_end,
                remaining_vbi,
                base_offset,
                self._sequence,
            )
            self._sequence += 1
            messages.append(message)
            cursor = packet_end

        return messages, cursor

    def _parse_publish(
        self,
        buffer: memoryview | bytearray,
        start: int,
        end: int,
        remaining_vbi: Any,
        base_offset: int,
        sequence: int,
    ) -> PublishMessage:
        fixed_byte = buffer[start]
        packet_type = fixed_byte >> 4
        flags = fixed_byte & 0x0F
        dup = bool(flags & 0x08)
        qos = (flags >> 1) & 0x03
        retain = bool(flags & 0x01)
        remaining_length_offset = base_offset + start + 1
        fixed_header_length = 1 + remaining_vbi.size
        header_after_rl = start + fixed_header_length
        cursor = header_after_rl

        if cursor + 2 > end:
            raise MqttParseError("truncated PUBLISH topic length",
                                 offset=base_offset + cursor, field="topic_name")
        topic_length = (buffer[cursor] << 8) | buffer[cursor + 1]
        topic_length_offset = cursor
        cursor += 2
        topic_data_start = cursor
        topic_data_end = cursor + topic_length
        if topic_data_end > end:
            raise MqttParseError("PUBLISH topic length exceeds remaining length",
                                 offset=base_offset + topic_length_offset, field="topic_name")
        topic_bytes = bytes(buffer[topic_data_start:topic_data_end])
        try:
            wire_topic = topic_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise MqttParseError("invalid UTF-8 in PUBLISH topic",
                                 offset=base_offset + topic_data_start + exc.start,
                                 field="topic_name") from exc
        nul_index = wire_topic.find("\x00")
        if nul_index >= 0:
            raise MqttParseError("NUL character is not allowed in topic name",
                                 offset=base_offset + topic_data_start + nul_index,
                                 field="topic_name")
        if self.validate_topic_wildcards and ("+" in wire_topic or "#" in wire_topic):
            raise MqttProtocolError("PUBLISH topic name must not contain wildcards",
                                    offset=base_offset + topic_data_start, field="topic_name")
        cursor = topic_data_end

        packet_identifier: int | None = None
        if qos > 0:
            if cursor + 2 > end:
                raise MqttParseError("truncated PUBLISH packet identifier",
                                     offset=base_offset + cursor, field="packet_identifier")
            packet_identifier = (buffer[cursor] << 8) | buffer[cursor + 1]
            if self.validate_packet_identifier and packet_identifier == 0:
                raise MqttProtocolError("PUBLISH packet identifier must be non-zero for QoS > 0",
                                        offset=base_offset + cursor, field="packet_identifier")
            cursor += 2

        property_length_vbi = decode_vbi(
            buffer, cursor, end, base_offset=base_offset, field="property_length"
        )
        if property_length_vbi is None:
            raise MqttParseError("truncated PUBLISH property length",
                                 offset=base_offset + cursor, field="property_length")
        property_length = property_length_vbi.value
        properties_start = cursor + property_length_vbi.size
        properties_end = properties_start + property_length
        if properties_end > end:
            raise MqttParseError("PUBLISH property length exceeds remaining length",
                                 offset=base_offset + cursor, field="property_length")
        properties = parse_properties(
            memoryview(buffer),
            properties_start,
            properties_end,
            base_offset=base_offset,
            strict_duplicates=self.strict_duplicate_properties,
        )
        cursor = properties_end

        payload_start = cursor
        payload = bytes(buffer[payload_start:end])

        alias_entry = properties.get_entry(35)
        topic_alias = alias_entry.value if alias_entry is not None else None
        resolved_topic = wire_topic

        if topic_alias is not None:
            alias_offset = alias_entry.value_offset if alias_entry else base_offset + properties_start
            if not isinstance(topic_alias, int) or topic_alias == 0:
                raise TopicAliasInvalidError(
                    "Topic Alias 0 is not permitted",
                    offset=alias_offset,
                    field="topic_alias",
                )
            if topic_alias > self._alias_maximum:
                raise TopicAliasInvalidError(
                    f"Topic Alias {topic_alias} exceeds negotiated maximum {self._alias_maximum}",
                    offset=alias_offset,
                    field="topic_alias",
                )
            if wire_topic:
                self._aliases[topic_alias] = wire_topic
                resolved_topic = wire_topic
            else:
                bound_topic = self._aliases.get(topic_alias)
                if bound_topic is None:
                    raise MqttProtocolError(
                        f"Topic Alias {topic_alias} has no binding and the topic name is empty",
                        offset=alias_offset,
                        field="topic_alias",
                        reason_code=0x82,
                    )
                resolved_topic = bound_topic
        elif not wire_topic:
            raise MqttProtocolError(
                "PUBLISH with an empty topic name must include a Topic Alias",
                offset=base_offset + topic_length_offset,
                field="topic_name",
                reason_code=0x82,
            )

        return PublishMessage(
            sequence=sequence,
            packet_type=packet_type,
            flags=flags,
            dup=dup,
            qos=qos,
            retain=retain,
            packet_identifier=packet_identifier,
            topic=resolved_topic,
            wire_topic=wire_topic,
            topic_alias=topic_alias,
            properties=properties,
            payload=payload,
            offset=base_offset + start,
            remaining_length_offset=remaining_length_offset,
            fixed_header_length=fixed_header_length,
            remaining_length=remaining_vbi.value,
            packet_end=base_offset + end,
        )


def parse_publish_stream(
    data: bytes | bytearray | memoryview,
    *,
    topic_alias_maximum: int = MAX_ALIAS,
) -> list[PublishMessage]:
    """Parse a complete concatenated PUBLISH stream in one call."""
    parser = PublishStreamParser(topic_alias_maximum=topic_alias_maximum)
    return parser.parse_all(data)


def iter_fragmented_publishes(
    chunks: Iterable[bytes | bytearray | memoryview],
    *,
    topic_alias_maximum: int = MAX_ALIAS,
) -> list[PublishMessage]:
    """Feed arbitrary chunks through one connection parser and return messages."""
    parser = PublishStreamParser(topic_alias_maximum=topic_alias_maximum)
    return parser.feed_chunks(chunks)


class PublishSubscriber:
    """Collects complete messages and enforces one delivery per parsed packet."""

    def __init__(
        self,
        *,
        topic_alias_maximum: int = MAX_ALIAS,
        handler: Callable[[PublishMessage], Any] | None = None,
    ) -> None:
        self.parser = PublishStreamParser(topic_alias_maximum=topic_alias_maximum)
        self.messages: list[PublishMessage] = []
        self.handler = handler
        self.delivery_count = 0

    def feed(self, chunk: bytes | bytearray | memoryview) -> list[PublishMessage]:
        completed = self.parser.feed(chunk)
        for message in completed:
            self.messages.append(message)
            self.delivery_count += 1
            if self.handler is not None:
                self.handler(message)
        return completed

    def eof(self) -> None:
        self.parser.eof()

    @property
    def alias_bindings(self) -> dict[int, str]:
        return self.parser.alias_bindings
