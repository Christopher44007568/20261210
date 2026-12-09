"""Exception types and offset metadata for gRPC-Web framing."""

from __future__ import annotations

from typing import Any


class GrpcWebFramerError(ValueError):
    """Base class for malformed gRPC-Web response streams.

    ``offset`` is the position in the decoded gRPC-Web byte stream.  In text
    mode, ``raw_offset`` is the corresponding position in the base64 input
    when a failure occurs before binary framing can begin.
    """

    reason = "framing_error"

    def __init__(
        self,
        message: str,
        *,
        offset: int | None = None,
        raw_offset: int | None = None,
        frame_index: int | None = None,
        reason: str | None = None,
        **details: Any,
    ) -> None:
        super().__init__(message)
        self.offset = offset
        self.raw_offset = raw_offset
        self.frame_index = frame_index
        self.reason = reason or type(self).reason
        self.details = details

    def __str__(self) -> str:
        locations: list[str] = []
        if self.offset is not None:
            locations.append(f"offset={self.offset}")
        if self.raw_offset is not None:
            locations.append(f"raw_offset={self.raw_offset}")
        if self.frame_index is not None:
            locations.append(f"frame_index={self.frame_index}")
        suffix = f" ({', '.join(locations)})" if locations else ""
        return f"{super().__str__()}{suffix}"


class IncompleteGrpcWebStreamError(GrpcWebFramerError):
    """The stream ended before a frame or trailer was complete."""

    reason = "incomplete_stream"

    def __init__(
        self,
        message: str,
        *,
        offset: int | None = None,
        expected_length: int | None = None,
        received_length: int | None = None,
        missing_length: int | None = None,
        eof_offset: int | None = None,
        **details: Any,
    ) -> None:
        super().__init__(message, offset=offset, **details)
        self.expected_length = expected_length
        self.received_length = received_length
        self.missing_length = missing_length
        self.eof_offset = eof_offset


class MissingGrpcWebTrailerError(IncompleteGrpcWebStreamError):
    """All supplied frames were parsed, but no complete trailer was found."""

    reason = "missing_trailer"


class InvalidGrpcWebFrameError(GrpcWebFramerError):
    """A frame header, length, or frame ordering is invalid."""

    reason = "invalid_frame"


class InvalidGrpcWebTrailerError(GrpcWebFramerError):
    """A trailer frame did not contain valid HTTP/metadata encoding."""

    reason = "invalid_trailer"


class GrpcWebDecompressionError(GrpcWebFramerError):
    """A compressed message could not be decoded."""

    reason = "decompression_failed"


class InvalidGrpcWebTextError(GrpcWebFramerError):
    """The ``application/grpc-web-text`` body was not valid base64."""

    reason = "invalid_base64"
