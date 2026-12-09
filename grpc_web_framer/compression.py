"""Streaming decompression with transparent gzip/zlib/raw-deflate detection."""

from __future__ import annotations

import zlib

from .errors import GrpcWebDecompressionError


class StreamingMessageDecompressor:
    """Decode one compressed gRPC message without buffering the whole frame."""

    def __init__(self, *, offset: int | None = None) -> None:
        self._offset = offset
        self._decompressor: zlib.Decompress | None = None
        self._prefix = bytearray()
        self._mode = "pending"

    def feed(self, chunk: bytes | bytearray | memoryview) -> bytes:
        try:
            if self._decompressor is None:
                self._prefix.extend(chunk)
                if len(self._prefix) < 2:
                    return b""
                header = bytes(self._prefix[:2])
                if header == b"\x1f\x8b":
                    wbits = zlib.MAX_WBITS | 16
                    self._mode = "gzip"
                elif header[0] == 0x78:
                    wbits = zlib.MAX_WBITS
                    self._mode = "zlib"
                else:
                    wbits = -zlib.MAX_WBITS
                    self._mode = "raw-deflate"
                self._decompressor = zlib.decompressobj(wbits)
                pending = bytes(self._prefix)
                self._prefix.clear()
                return self._decompressor.decompress(pending)
            return self._decompressor.decompress(bytes(chunk))
        except zlib.error as exc:
            raise GrpcWebDecompressionError(
                f"invalid {self._mode} compressed message: {exc}",
                offset=self._offset,
                reason="decompression_failed",
            ) from exc

    def finish(self) -> bytes:
        try:
            if self._decompressor is None:
                raise GrpcWebDecompressionError(
                    "compressed message ended before its compression header",
                    offset=self._offset,
                )
            tail = self._decompressor.flush()
            if not self._decompressor.eof:
                raise GrpcWebDecompressionError(
                    f"truncated {self._mode} compressed message",
                    offset=self._offset,
                )
            if self._decompressor.unused_data:
                raise GrpcWebDecompressionError(
                    f"trailing bytes after {self._mode} compressed message",
                    offset=self._offset,
                )
            return tail
        except zlib.error as exc:
            raise GrpcWebDecompressionError(
                f"failed to finish {self._mode} compressed message: {exc}",
                offset=self._offset,
            ) from exc
