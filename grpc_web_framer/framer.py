"""Incremental parser for gRPC-Web response frame streams."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import unquote_to_bytes

from .codec import COMPRESSED_FLAG, FRAME_HEADER_SIZE, TRAILER_FRAME
from .compression import StreamingMessageDecompressor
from .errors import (
    GrpcWebFramerError,
    IncompleteGrpcWebStreamError,
    InvalidGrpcWebFrameError,
    InvalidGrpcWebTrailerError,
    MissingGrpcWebTrailerError,
)
from .models import GrpcWebMessage, GrpcWebTrailer, ParseResult
from .text import StreamingBase64Decoder

_STATUS_RE = re.compile(r"[0-9]+\Z")
_ENCODING_ALIASES = {
    "binary": "binary",
    "grpc-web": "binary",
    "grpc_web": "binary",
    "grpcweb": "binary",
    "grpc-web+proto": "binary",
    "grpcweb+proto": "binary",
    "proto": "binary",
    "application/grpc-web+proto": "binary",
    "application/grpc-web": "binary",
    "text": "text",
    "base64": "text",
    "grpc-web-text": "text",
    "grpc_web_text": "text",
    "grpcwebtext": "text",
    "grpc-web-text+proto": "text",
    "grpcweb-text+proto": "text",
    "application/grpc-web-text+proto": "text",
    "application/grpc-web-text": "text",
    "auto": "auto",
    "detect": "auto",
}


def normalize_encoding(encoding: str | None) -> str:
    if encoding is None:
        return "binary"
    if not isinstance(encoding, str):
        raise TypeError("encoding must be a string")
    normalized = encoding.lower().split(";", 1)[0].strip().replace("_", "-")
    try:
        return _ENCODING_ALIASES[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported gRPC-Web encoding: {encoding!r}") from exc


def _decode_grpc_message(value: str) -> str:
    try:
        return unquote_to_bytes(value).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidGrpcWebTrailerError(
            f"grpc-message is not valid percent-encoded UTF-8: {exc}",
            reason="invalid_grpc_message",
        ) from exc


def _parse_trailer_payload(
    payload: bytes, *, frame_offset: int, payload_offset: int
) -> GrpcWebTrailer:
    headers: list[tuple[str, str]] = []
    metadata: dict[str, list[str]] = {}
    line_start = 0
    position = 0

    while position < len(payload):
        crlf = payload.find(b"\r\n", position)
        lf = payload.find(b"\n", position)
        separators = [candidate for candidate in (crlf, lf) if candidate >= 0]
        if not separators:
            line = payload[position:]
            separator_length = 0
            next_position = len(payload)
        else:
            separator = min(separators)
            line = payload[position:separator]
            separator_length = 2 if payload[separator:separator + 2] == b"\r\n" else 1
            next_position = separator + separator_length

        if line:
            colon = line.find(b":")
            if colon <= 0:
                raise InvalidGrpcWebTrailerError(
                    "trailer header line does not contain a name/value colon",
                    offset=payload_offset + line_start,
                    frame_index=None,
                    reason="invalid_trailer_header_line",
                    line=line[:128].decode("utf-8", errors="replace"),
                )
            name_bytes = line[:colon].strip(b" \t")
            value_bytes = line[colon + 1 :].strip(b" \t")
            try:
                name = name_bytes.decode("ascii")
                value = value_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise InvalidGrpcWebTrailerError(
                    "trailer header contains non-text bytes",
                    offset=payload_offset + line_start,
                    reason="invalid_trailer_header_encoding",
                ) from exc
            if not name:
                raise InvalidGrpcWebTrailerError(
                    "trailer header name is empty",
                    offset=payload_offset + line_start,
                    reason="empty_trailer_header_name",
                )
            headers.append((name, value))
            metadata.setdefault(name.lower(), []).append(value)

        position = next_position
        line_start = position

    status_values = metadata.get("grpc-status")
    if not status_values:
        raise InvalidGrpcWebTrailerError(
            "gRPC-Web trailer is missing grpc-status",
            offset=frame_offset,
            reason="missing_grpc_status",
        )
    status_text = status_values[-1].strip()
    if not _STATUS_RE.fullmatch(status_text):
        raise InvalidGrpcWebTrailerError(
            f"invalid grpc-status value: {status_text!r}",
            offset=frame_offset,
            reason="invalid_grpc_status",
        )

    message_values = metadata.get("grpc-message")
    grpc_message = (
        _decode_grpc_message(message_values[-1]) if message_values is not None else None
    )
    return GrpcWebTrailer(
        status_code=int(status_text),
        grpc_message=grpc_message,
        headers=tuple(headers),
        metadata={name: tuple(values) for name, values in metadata.items()},
        frame_offset=frame_offset,
        payload_offset=payload_offset,
        raw=payload,
    )


class BinaryGrpcWebFramer:
    """Incremental parser for raw ``application/grpc-web+proto`` bytes."""

    def __init__(
        self,
        *,
        max_frame_length: int | None = None,
        max_message_size: int | None = None,
        decompress: bool = True,
    ) -> None:
        if max_frame_length is not None and max_frame_length < FRAME_HEADER_SIZE:
            raise ValueError("max_frame_length must be at least the frame header size")
        self.max_frame_length = max_frame_length
        self.max_message_size = max_message_size
        self.decompress = decompress

        self._state = "header"
        self._header_carry = bytearray()
        self._header_start = 0
        self._bytes_seen = 0
        self._message_count = 0
        self._trailer: GrpcWebTrailer | None = None
        self._finished = False

        self._frame_kind = ""
        self._frame_start = 0
        self._payload_offset = 0
        self._frame_length = 0
        self._payload_received = 0
        self._compressed = False
        self._done_offset = 0
        self._content = bytearray()
        self._trailer_payload = bytearray()
        self._decompressor: StreamingMessageDecompressor | None = None

    @property
    def trailer(self) -> GrpcWebTrailer | None:
        return self._trailer

    @property
    def message_count(self) -> int:
        return self._message_count

    @property
    def bytes_seen(self) -> int:
        return self._bytes_seen

    @property
    def buffered_bytes(self) -> int:
        """Logical bytes retained across ``feed`` calls.

        This excludes caller-owned input chunks and completed ``Message``
        objects returned by ``feed``.  The default complete-message API still
        accumulates the current message payload until that frame completes.
        """

        return (
            len(self._header_carry)
            + len(self._content)
            + len(self._trailer_payload)
        )

    def feed(self, data: bytes | bytearray | memoryview) -> list[GrpcWebMessage | GrpcWebTrailer]:
        if self._finished:
            raise GrpcWebFramerError(
                "framer has already been finished",
                offset=self._bytes_seen,
                reason="framer_finished",
            )
        view = memoryview(data)
        if view.nbytes != len(data):
            raise TypeError("framer input must be a contiguous byte buffer")
        self._bytes_seen += view.nbytes
        events: list[GrpcWebMessage | GrpcWebTrailer] = []
        position = 0
        length = len(view)

        while position < length:
            if self._state == "done":
                raise InvalidGrpcWebFrameError(
                    "bytes received after the gRPC-Web trailer frame",
                    offset=self._done_offset,
                    reason="bytes_after_trailer",
                )

            if self._state == "header":
                if self._header_carry:
                    needed = FRAME_HEADER_SIZE - len(self._header_carry)
                    take = min(needed, length - position)
                    self._header_carry.extend(view[position:position + take])
                    position += take
                    if len(self._header_carry) < FRAME_HEADER_SIZE:
                        break
                    header = bytes(self._header_carry)
                    self._header_carry.clear()
                    self._begin_header(header)
                else:
                    if length - position < FRAME_HEADER_SIZE:
                        self._header_carry.extend(view[position:])
                        position = length
                        break
                    header = bytes(view[position:position + FRAME_HEADER_SIZE])
                    position += FRAME_HEADER_SIZE
                    self._begin_header(header)

            if self._state == "payload":
                available = length - position
                remaining = self._frame_length - self._payload_received
                take = min(available, remaining)
                chunk = view[position:position + take]
                self._consume_payload_chunk(chunk)
                self._payload_received += take
                position += take

                if self._payload_received == self._frame_length:
                    event = self._complete_frame()
                    events.append(event)

        return events

    def finish(self) -> GrpcWebTrailer:
        if self._finished:
            if self._trailer is None:
                raise MissingGrpcWebTrailerError("framer finished without a trailer")
            return self._trailer

        if self._state == "header" and self._header_carry:
            raise IncompleteGrpcWebStreamError(
                "response ended while reading a gRPC-Web frame header",
                offset=self._header_start,
                expected_length=FRAME_HEADER_SIZE,
                received_length=len(self._header_carry),
                missing_length=FRAME_HEADER_SIZE - len(self._header_carry),
                eof_offset=self._bytes_seen,
                reason="incomplete_header",
            )
        if self._state == "payload":
            raise IncompleteGrpcWebStreamError(
                "response ended before the declared frame payload was complete",
                offset=self._frame_start,
                expected_length=self._frame_length,
                received_length=self._payload_received,
                missing_length=self._frame_length - self._payload_received,
                eof_offset=self._bytes_seen,
                reason="incomplete_payload",
            )
        if self._trailer is None:
            raise MissingGrpcWebTrailerError(
                "gRPC-Web response ended without a complete trailer frame",
                offset=self._bytes_seen,
                eof_offset=self._bytes_seen,
                reason="missing_trailer",
            )

        self._finished = True
        return self._trailer

    def close(self) -> GrpcWebTrailer:
        return self.finish()

    def _frame_end_offset(self) -> int:
        return self._header_start + FRAME_HEADER_SIZE + self._frame_length

    def _begin_header(self, header: bytes) -> None:
        first = header[0]
        declared_length = int.from_bytes(header[1:FRAME_HEADER_SIZE], "big")
        self._frame_start = self._header_start
        self._payload_offset = self._header_start + FRAME_HEADER_SIZE

        is_trailer = bool(first & TRAILER_FRAME)
        self._compressed = bool(first & COMPRESSED_FLAG)
        if first not in (
            0x00,
            COMPRESSED_FLAG,
            TRAILER_FRAME,
            TRAILER_FRAME | COMPRESSED_FLAG,
        ):
            raise InvalidGrpcWebFrameError(
                f"invalid gRPC-Web frame header first byte 0x{first:02x}",
                offset=self._header_start,
                reason="invalid_frame_header_byte",
                first_byte=first,
            )
        self._frame_kind = "trailer" if is_trailer else "message"

        if self.max_frame_length is not None and declared_length > self.max_frame_length:
            raise InvalidGrpcWebFrameError(
                f"declared frame length {declared_length} exceeds limit {self.max_frame_length}",
                offset=self._header_start,
                reason="frame_length_limit",
                declared_length=declared_length,
            )

        self._frame_length = declared_length
        self._payload_received = 0
        self._content.clear()
        self._trailer_payload.clear()
        if self._compressed and self.decompress:
            self._decompressor = StreamingMessageDecompressor(offset=self._payload_offset)
        else:
            self._decompressor = None
        self._state = "payload"

    def _consume_payload_chunk(self, chunk: memoryview) -> None:
        if self._frame_kind == "trailer":
            target = self._trailer_payload
        else:
            target = self._content

        if self._decompressor is not None:
            decompressed = self._decompressor.feed(chunk)
            if decompressed:
                target.extend(decompressed)
        else:
            target.extend(chunk)

        if (
            self._frame_kind == "message"
            and self.max_message_size is not None
            and len(self._content) > self.max_message_size
        ):
            raise GrpcWebFramerError(
                f"message size {len(self._content)} exceeds limit {self.max_message_size}",
                offset=self._payload_offset,
                reason="message_size_limit",
            )

    def _complete_frame(self) -> GrpcWebMessage | GrpcWebTrailer:
        frame_end = self._frame_start + FRAME_HEADER_SIZE + self._frame_length
        if self._frame_kind == "message":
            if self._decompressor is not None:
                tail = self._decompressor.finish()
                if tail:
                    self._content.extend(tail)
            content = bytes(self._content)
            message = GrpcWebMessage(
                index=self._message_count,
                content=content,
                compressed=self._compressed,
                frame_offset=self._frame_start,
                payload_offset=self._payload_offset,
                frame_length=self._frame_length,
                decompressed_size=len(content),
            )
            self._message_count += 1
            self._reset_to_header(frame_end)
            return message

        if self._decompressor is not None:
            tail = self._decompressor.finish()
            if tail:
                self._trailer_payload.extend(tail)
        trailer = _parse_trailer_payload(
            bytes(self._trailer_payload),
            frame_offset=self._frame_start,
            payload_offset=self._payload_offset,
        )
        self._trailer = trailer
        self._done_offset = frame_end
        self._reset_to_header(frame_end)
        self._state = "done"
        return trailer

    def _reset_to_header(self, next_header_start: int) -> None:
        self._state = "header"
        self._header_start = next_header_start
        self._frame_kind = ""
        self._frame_length = 0
        self._payload_received = 0
        self._compressed = False
        self._decompressor = None
        self._content.clear()
        self._trailer_payload.clear()


class GrpcWebFramer:
    """Incremental gRPC-Web response framer with binary and text modes.

    Feed arbitrary byte chunks with :meth:`feed` and call :meth:`finish` after
    the final transport chunk.  Completed messages and the trailer are returned
    from ``feed`` as they become complete.  ``finish`` performs the required
    end-of-stream/trailer validation and returns the trailer.
    """

    def __init__(
        self,
        *,
        encoding: str | None = "binary",
        content_type: str | None = None,
        max_frame_length: int | None = None,
        max_message_size: int | None = None,
        decompress: bool = True,
    ) -> None:
        requested = normalize_encoding(content_type if content_type is not None else encoding)
        self._requested_encoding = requested
        self._encoding = requested if requested != "auto" else None
        self._binary = BinaryGrpcWebFramer(
            max_frame_length=max_frame_length,
            max_message_size=max_message_size,
            decompress=decompress,
        )
        self._text_decoder = StreamingBase64Decoder() if self._encoding == "text" else None
        self._finished = False

    @property
    def encoding(self) -> str:
        return self._encoding or self._requested_encoding

    @property
    def trailer(self) -> GrpcWebTrailer | None:
        return self._binary.trailer

    @property
    def message_count(self) -> int:
        return self._binary.message_count

    @property
    def buffered_bytes(self) -> int:
        total = self._binary.buffered_bytes
        if self._text_decoder is not None:
            total += len(self._text_decoder._pending)
        return total

    def feed(self, data: bytes | bytearray | memoryview) -> list[GrpcWebMessage | GrpcWebTrailer]:
        if self._finished:
            raise GrpcWebFramerError("framer has already been finished", reason="framer_finished")
        if self._encoding is None:
            self._encoding = "text" if _looks_like_base64_text(data) else "binary"
            if self._encoding == "text":
                self._text_decoder = StreamingBase64Decoder()

        if self._encoding == "text" and self._text_decoder is not None:
            decoded = self._text_decoder.feed(data)
            if not decoded:
                return []
            return self._binary.feed(decoded)
        return self._binary.feed(data)

    def finish(self) -> GrpcWebTrailer:
        if self._finished:
            if self._binary.trailer is None:
                raise MissingGrpcWebTrailerError("framer finished without a trailer")
            return self._binary.trailer

        if self._encoding == "text" and self._text_decoder is not None:
            tail = self._text_decoder.finish()
            if tail:
                self._binary.feed(tail)
        trailer = self._binary.finish()
        self._finished = True
        return trailer

    def close(self) -> GrpcWebTrailer:
        return self.finish()

    def parse(self, data: bytes | bytearray | memoryview) -> ParseResult:
        events = self.feed(data)
        trailer = self.finish()
        messages = [event for event in events if isinstance(event, GrpcWebMessage)]
        return ParseResult(messages=messages, trailer=trailer)


def _looks_like_base64_text(data: bytes | bytearray | memoryview, limit: int = 256) -> bool:
    sample = bytes(data[:limit]).lstrip(b" \t\r\n\v\f")
    if not sample:
        return False
    alphabet = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")
    return all(byte in alphabet or byte in b" \t\r\n\v\f" for byte in sample)


def parse_grpc_web_response(
    data: bytes | bytearray | memoryview,
    *,
    encoding: str | None = "binary",
    content_type: str | None = None,
    max_frame_length: int | None = None,
    max_message_size: int | None = None,
    decompress: bool = True,
) -> ParseResult:
    """Parse a complete gRPC-Web response in one call."""

    framer = GrpcWebFramer(
        encoding=encoding,
        content_type=content_type,
        max_frame_length=max_frame_length,
        max_message_size=max_message_size,
        decompress=decompress,
    )
    return framer.parse(data)


def parse_chunks(
    chunks: Iterable[bytes | bytearray | memoryview],
    *,
    encoding: str | None = "binary",
    content_type: str | None = None,
    max_frame_length: int | None = None,
    max_message_size: int | None = None,
    decompress: bool = True,
) -> ParseResult:
    """Parse a sequence of transport chunks using the incremental state machine."""

    framer = GrpcWebFramer(
        encoding=encoding,
        content_type=content_type,
        max_frame_length=max_frame_length,
        max_message_size=max_message_size,
        decompress=decompress,
    )
    messages: list[GrpcWebMessage] = []
    for chunk in chunks:
        for event in framer.feed(chunk):
            if isinstance(event, GrpcWebMessage):
                messages.append(event)
    trailer = framer.finish()
    return ParseResult(messages=messages, trailer=trailer)


def iter_grpc_web_events(
    chunks: Iterable[bytes | bytearray | memoryview],
    *,
    encoding: str | None = "binary",
    **kwargs: Any,
) -> Iterator[GrpcWebMessage | GrpcWebTrailer]:
    """Yield messages and the trailer as soon as their frames are complete."""

    framer = GrpcWebFramer(encoding=encoding, **kwargs)
    for chunk in chunks:
        yield from framer.feed(chunk)
    framer.finish()


def iter_grpc_web_messages(
    chunks: Iterable[bytes | bytearray | memoryview],
    *,
    encoding: str | None = "binary",
    **kwargs: Any,
) -> Iterator[GrpcWebMessage]:
    """Yield only complete messages from a chunk iterator."""

    for event in iter_grpc_web_events(chunks, encoding=encoding, **kwargs):
        if isinstance(event, GrpcWebMessage):
            yield event


# Descriptive aliases for callers that prefer protocol-specific class names.
GrpcWebResponseFramer = GrpcWebFramer
GRPCWebFramer = GrpcWebFramer
GrpcWebStreamDecoder = GrpcWebFramer
DecodeGrpcWebResponse = parse_grpc_web_response
