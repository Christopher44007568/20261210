"""Error types with stream-absolute byte offsets."""

from __future__ import annotations

from dataclasses import dataclass


class Mqtt5Error(Exception):
    """Base class for all MQTT 5 parser failures."""

    reason_code: int = 0x81

    def __init__(
        self,
        message: str,
        *,
        offset: int | None = None,
        field: str | None = None,
        reason_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.offset = offset
        self.field = field
        if reason_code is not None:
            self.reason_code = reason_code

    def __str__(self) -> str:
        location = "" if self.offset is None else f" at stream offset {self.offset}"
        field = "" if not self.field else f" ({self.field})"
        return f"{self.args[0]}{field}{location} [0x{self.reason_code:02X}]"


class MqttParseError(Mqtt5Error):
    """The bytes cannot be parsed as a valid MQTT 5 PUBLISH packet."""

    reason_code = 0x81


class MqttProtocolError(Mqtt5Error):
    """The packet is structurally readable but violates MQTT 5 protocol state/rules."""

    reason_code = 0x82


class TopicAliasInvalidError(MqttProtocolError):
    """Topic alias is zero, outside the negotiated maximum, or unbound with an empty topic."""

    reason_code = 0x94


class IncompleteStreamError(MqttParseError):
    """EOF was reached while a packet or field was still incomplete."""

    reason_code = 0x81


@dataclass(frozen=True, slots=True)
class ErrorRecord:
    """Serializable error projection used by batch/verification helpers."""

    message: str
    offset: int | None
    field: str | None
    reason_code: int

    @classmethod
    def from_error(cls, error: Mqtt5Error) -> "ErrorRecord":
        return cls(str(error.args[0]), error.offset, error.field, error.reason_code)
