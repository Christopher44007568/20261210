"""Public message model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .properties import PropertyTable


@dataclass(frozen=True, slots=True)
class PublishMessage:
    """One complete MQTT 5 PUBLISH application message.

    The topic is the resolved connection topic: an empty wire topic with a
    valid Topic Alias is replaced by the alias's current binding.  ``wire_topic``
    retains the exact Topic Name field from the packet.
    """

    sequence: int
    packet_type: int
    flags: int
    dup: bool
    qos: int
    retain: bool
    packet_identifier: int | None
    topic: str
    wire_topic: str
    topic_alias: int | None
    properties: PropertyTable
    payload: bytes
    offset: int
    remaining_length_offset: int
    fixed_header_length: int
    remaining_length: int
    packet_end: int

    @property
    def payload_length(self) -> int:
        return len(self.payload)

    @property
    def packet_length(self) -> int:
        return self.packet_end - self.offset

    @property
    def user_properties(self) -> tuple[tuple[str, str], ...]:
        return self.properties.user_properties

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly projection; bytes are decoded as Latin-1? No: hex."""
        return {
            "sequence": self.sequence,
            "topic": self.topic,
            "wire_topic": self.wire_topic,
            "topic_alias": self.topic_alias,
            "qos": self.qos,
            "retain": self.retain,
            "dup": self.dup,
            "packet_identifier": self.packet_identifier,
            "payload_hex": self.payload.hex(),
            "properties": self.properties.as_list(),
            "offset": self.offset,
            "packet_end": self.packet_end,
            "packet_length": self.packet_length,
        }


@dataclass(slots=True)
class DeliveryRecord:
    """Result of delivering one complete message through a sink."""

    message: PublishMessage
    delivered_at: int = field(default=0)
