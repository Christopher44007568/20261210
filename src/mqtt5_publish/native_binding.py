"""Optional ctypes binding for the C11 high-throughput parser core."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import MqttParseError, MqttProtocolError
from .model import PublishMessage
from .properties import PropertyTable, parse_properties


class NativeLibraryUnavailable(RuntimeError):
    """The compiled native core is not present for this platform."""


class _Mqtt5Property(ctypes.Structure):
    _fields_ = [
        ("identifier", ctypes.c_uint8),
        ("kind", ctypes.c_uint8),
        ("integer", ctypes.c_uint64),
        ("data", ctypes.c_void_p),
        ("length", ctypes.c_size_t),
        ("offset", ctypes.c_size_t),
    ]


class _Mqtt5Message(ctypes.Structure):
    _fields_ = [
        ("sequence", ctypes.c_size_t),
        ("offset", ctypes.c_size_t),
        ("packet_end", ctypes.c_size_t),
        ("remaining_length_offset", ctypes.c_size_t),
        ("fixed_header_length", ctypes.c_size_t),
        ("remaining_length", ctypes.c_uint64),
        ("properties_offset", ctypes.c_size_t),
        ("header", ctypes.c_uint8),
        ("packet_type", ctypes.c_uint8),
        ("qos", ctypes.c_uint8),
        ("dup", ctypes.c_uint8),
        ("retain", ctypes.c_uint8),
        ("packet_identifier", ctypes.c_uint16),
        ("topic_alias", ctypes.c_uint16),
        ("topic", ctypes.c_void_p),
        ("topic_len", ctypes.c_size_t),
        ("wire_topic", ctypes.c_void_p),
        ("wire_topic_len", ctypes.c_size_t),
        ("payload", ctypes.c_void_p),
        ("payload_len", ctypes.c_size_t),
        ("properties_raw", ctypes.c_void_p),
        ("properties_raw_len", ctypes.c_size_t),
        ("properties", ctypes.POINTER(_Mqtt5Property)),
        ("property_count", ctypes.c_size_t),
    ]


class _Mqtt5Error(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_int),
        ("offset", ctypes.c_size_t),
        ("field", ctypes.c_char * 64),
        ("message", ctypes.c_char * 256),
    ]


_CALLBACK_TYPE = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(_Mqtt5Message), ctypes.c_void_p
)


@dataclass(slots=True)
class _NativeRecord:
    sequence: int
    offset: int
    packet_end: int
    remaining_length_offset: int
    fixed_header_length: int
    remaining_length: int
    properties_offset: int
    header: int
    qos: int
    dup: bool
    retain: bool
    packet_identifier: int | None
    topic_alias: int | None
    topic: bytes
    wire_topic: bytes
    payload: bytes
    properties_raw: bytes


def default_library_path() -> Path:
    return Path(__file__).resolve().parent / "native" / "libmqtt5_fast.so"


def load_native_library(path: str | os.PathLike[str] | None = None):
    library_path = Path(path) if path is not None else default_library_path()
    if not library_path.is_file():
        raise NativeLibraryUnavailable(f"native parser library not found: {library_path}")
    library = ctypes.CDLL(str(library_path))
    library.mqtt5_parser_new.argtypes = [ctypes.c_uint16]
    library.mqtt5_parser_new.restype = ctypes.c_void_p
    library.mqtt5_parser_free.argtypes = [ctypes.c_void_p]
    library.mqtt5_parser_free.restype = None
    library.mqtt5_parser_feed.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        _CALLBACK_TYPE,
        ctypes.c_void_p,
        ctypes.POINTER(_Mqtt5Error),
    ]
    library.mqtt5_parser_feed.restype = ctypes.c_int
    library.mqtt5_parser_eof.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Mqtt5Error)]
    library.mqtt5_parser_eof.restype = ctypes.c_int
    library.mqtt5_parser_memory_used.argtypes = [ctypes.c_void_p]
    library.mqtt5_parser_memory_used.restype = ctypes.c_size_t
    library.mqtt5_parser_alias_count.argtypes = [ctypes.c_void_p]
    library.mqtt5_parser_alias_count.restype = ctypes.c_size_t
    library.mqtt5_version.argtypes = []
    library.mqtt5_version.restype = ctypes.c_char_p
    return library


class NativePublishParser:
    """Stateful parser backed by the C11 core and exposed through the Python model."""

    def __init__(
        self,
        *,
        topic_alias_maximum: int = 65535,
        library_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self._lib = load_native_library(library_path)
        self._handle = self._lib.mqtt5_parser_new(topic_alias_maximum)
        if not self._handle:
            raise MemoryError("failed to allocate native MQTT5 parser")
        self._records: list[_NativeRecord] = []
        self._callback = _CALLBACK_TYPE(self._on_message)
        self._aliases: dict[int, str] = {}
        self._failed: MqttParseError | None = None
        self._total_fed = 0

    def __del__(self) -> None:
        handle = getattr(self, "_handle", None)
        if handle:
            self._lib.mqtt5_parser_free(handle)
            self._handle = 0

    @property
    def alias_bindings(self) -> dict[int, str]:
        return dict(self._aliases)

    @property
    def total_fed(self) -> int:
        return self._total_fed

    def memory_used(self) -> int:
        return int(self._lib.mqtt5_parser_memory_used(self._handle))

    def alias_count(self) -> int:
        return int(self._lib.mqtt5_parser_alias_count(self._handle))

    def version(self) -> str:
        return self._lib.mqtt5_version().decode("ascii")

    def _on_message(self, message_pointer: ctypes.POINTER[_Mqtt5Message], _user_data: int) -> int:
        message = message_pointer.contents

        def read_bytes(address: int, length: int) -> bytes:
            return ctypes.string_at(address, length) if address and length else b""

        packet_identifier = message.packet_identifier if message.qos > 0 else None
        topic_alias = message.topic_alias if message.topic_alias else None
        record = _NativeRecord(
            sequence=message.sequence,
            offset=message.offset,
            packet_end=message.packet_end,
            remaining_length_offset=message.remaining_length_offset,
            fixed_header_length=message.fixed_header_length,
            remaining_length=message.remaining_length,
            properties_offset=message.properties_offset,
            header=message.header,
            qos=message.qos,
            dup=bool(message.dup),
            retain=bool(message.retain),
            packet_identifier=packet_identifier,
            topic_alias=topic_alias,
            topic=read_bytes(message.topic, message.topic_len),
            wire_topic=read_bytes(message.wire_topic, message.wire_topic_len),
            payload=read_bytes(message.payload, message.payload_len),
            properties_raw=read_bytes(message.properties_raw, message.properties_raw_len),
        )
        self._records.append(record)
        if topic_alias is not None and record.wire_topic:
            self._aliases[topic_alias] = record.wire_topic.decode("utf-8")
        elif topic_alias is not None:
            self._aliases[topic_alias] = record.topic.decode("utf-8")
        return 0

    def _raise_error(self, error: _Mqtt5Error) -> None:
        message = error.message.split(b"\0", 1)[0].decode("utf-8", "replace")
        field = error.field.split(b"\0", 1)[0].decode("ascii", "replace") or None
        reason_code = int(error.code) or 0x81
        if reason_code in (0x82, 0x94):
            from .errors import TopicAliasInvalidError

            error_type = TopicAliasInvalidError if reason_code == 0x94 else MqttProtocolError
            raised = error_type(message, offset=int(error.offset), field=field,
                                 reason_code=reason_code)
        else:
            raised = MqttParseError(message, offset=int(error.offset), field=field,
                                    reason_code=reason_code)
        self._failed = raised
        raise raised

    def feed(self, data: bytes | bytearray | memoryview) -> list[PublishMessage]:
        if self._failed is not None:
            raise self._failed
        payload = bytes(data)
        self._total_fed += len(payload)
        self._records.clear()
        error = _Mqtt5Error()
        buffer = ctypes.create_string_buffer(payload, len(payload))
        status = self._lib.mqtt5_parser_feed(
            self._handle, buffer, len(payload), self._callback, None, ctypes.byref(error)
        )
        if status < 0:
            self._raise_error(error)
        records = self._records.copy()
        self._records.clear()
        return [self._to_message(record) for record in records]

    def eof(self) -> None:
        error = _Mqtt5Error()
        status = self._lib.mqtt5_parser_eof(self._handle, ctypes.byref(error))
        if status < 0:
            self._raise_error(error)

    def parse_all(self, data: bytes | bytearray | memoryview) -> list[PublishMessage]:
        messages = self.feed(data)
        self.eof()
        return messages

    def _to_message(self, record: _NativeRecord) -> PublishMessage:
        properties = parse_properties(
            memoryview(record.properties_raw),
            0,
            len(record.properties_raw),
            base_offset=record.properties_offset,
        )
        return PublishMessage(
            sequence=record.sequence,
            packet_type=record.header >> 4,
            flags=record.header & 0x0F,
            dup=record.dup,
            qos=record.qos,
            retain=record.retain,
            packet_identifier=record.packet_identifier,
            topic=record.topic.decode("utf-8"),
            wire_topic=record.wire_topic.decode("utf-8"),
            topic_alias=record.topic_alias,
            properties=properties,
            payload=record.payload,
            offset=record.offset,
            remaining_length_offset=record.remaining_length_offset,
            fixed_header_length=record.fixed_header_length,
            remaining_length=record.remaining_length,
            packet_end=record.packet_end,
        )


def native_available() -> bool:
    try:
        load_native_library()
    except NativeLibraryUnavailable:
        return False
    except OSError:
        return False
    return True
