"""Small encoders and wire constants used by tests, examples, and callers."""

from __future__ import annotations

import base64
import gzip
import zlib
from collections.abc import Mapping, Sequence
from urllib.parse import quote

DATA_FRAME = 0x00
TRAILER_FRAME = 0x80
COMPRESSED_FLAG = 0x01
FRAME_HEADER_SIZE = 5


def compress_message(payload: bytes, algorithm: str = "gzip") -> bytes:
    """Compress one gRPC-Web message using the requested wire algorithm."""

    normalized = algorithm.lower().replace("-", "")
    if normalized in {"gzip", "gz"}:
        return gzip.compress(payload, compresslevel=6, mtime=0)
    if normalized in {"zlib", "deflate", "z"}:
        return zlib.compress(payload, level=6)
    if normalized == "raw":
        compressor = zlib.compressobj(level=6, wbits=-15)
        return compressor.compress(payload) + compressor.flush()
    raise ValueError(f"unsupported compression algorithm: {algorithm!r}")


def encode_frame(
    payload: bytes | bytearray | memoryview,
    *,
    compressed: bool = False,
    trailer: bool = False,
) -> bytes:
    """Encode one five-byte-prefixed gRPC-Web frame."""

    body = bytes(payload)
    first = (TRAILER_FRAME if trailer else DATA_FRAME)
    if compressed:
        first |= COMPRESSED_FLAG
    return bytes((first,)) + len(body).to_bytes(4, "big") + body


def percent_encode_grpc_message(message: str) -> str:
    """Percent-encode a grpc-message value as required by gRPC metadata."""

    return quote(message, safe="")


def encode_trailer(
    headers: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    *,
    status: int = 0,
    message: str | None = None,
    include_status: bool = True,
) -> bytes:
    """Serialize a gRPC-Web trailer frame payload without its frame header."""

    lines: list[bytes] = []
    if include_status:
        lines.append(f"grpc-status: {int(status)}\r\n".encode("ascii"))
    if message is not None:
        lines.append(
            f"grpc-message: {percent_encode_grpc_message(message)}\r\n".encode("ascii")
        )

    if headers is not None:
        if isinstance(headers, Mapping):
            items: Sequence[tuple[str, str]] = list(headers.items())
        elif (
            isinstance(headers, tuple)
            and len(headers) == 2
            and all(isinstance(item, str) for item in headers)
        ):
            items = [headers]
        else:
            items = headers
        for name, value in items:
            if not isinstance(name, str) or not isinstance(value, str):
                raise TypeError("trailer header names and values must be strings")
            lines.append(f"{name}: {value}\r\n".encode("utf-8"))
    return b"".join(lines)


def encode_trailer_frame(
    headers: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    *,
    status: int = 0,
    message: str | None = None,
    compress: bool | str = False,
) -> bytes:
    """Encode a complete trailer frame."""

    trailer_payload = encode_trailer(headers, status=status, message=message)
    if compress:
        algorithm = "gzip" if compress is True else str(compress)
        trailer_payload = compress_message(trailer_payload, algorithm)
    return encode_frame(
        trailer_payload,
        trailer=True,
        compressed=bool(compress),
    )


def encode_response(
    messages: Sequence[bytes | bytearray | memoryview] = (),
    *,
    trailer_headers: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    status: int = 0,
    status_message: str | None = None,
    compress: bool | str = False,
    text: bool = False,
) -> bytes:
    """Build a complete binary or base64-text gRPC-Web response.

    ``compress=True`` uses gzip.  A string selects ``gzip``, ``zlib``, or
    ``raw``.
    """

    frames: list[bytes] = []
    for index, payload in enumerate(messages):
        raw = bytes(payload)
        if compress:
            algorithm = "gzip" if compress is True else str(compress)
            frames.append(encode_frame(compress_message(raw, algorithm), compressed=True))
        else:
            frames.append(encode_frame(raw))
    frames.append(
        encode_trailer_frame(trailer_headers, status=status, message=status_message)
    )
    response = b"".join(frames)
    if text:
        return base64.b64encode(response)
    return response


def encode_text_response(response: bytes) -> bytes:
    """Base64-encode an already-built binary gRPC-Web response."""

    return base64.b64encode(response)
