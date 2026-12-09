"""Public result objects returned by the framer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import NamedTuple


@dataclass(frozen=True, slots=True)
class GrpcWebMessage:
    """One complete gRPC-Web data frame.

    ``content`` is the decompressed gRPC message payload.  ``frame_offset`` is
    the start of the five-byte frame header in the decoded response stream.
    """

    index: int
    content: bytes
    compressed: bool
    frame_offset: int
    payload_offset: int
    frame_length: int
    decompressed_size: int

    @property
    def sequence(self) -> int:
        """One-based message sequence number."""
        return self.index + 1

    @property
    def payload(self) -> bytes:
        return self.content


@dataclass(frozen=True, slots=True)
class GrpcWebTrailer:
    """A complete gRPC-Web trailer frame and parsed metadata."""

    status_code: int
    grpc_message: str | None
    headers: tuple[tuple[str, str], ...]
    metadata: dict[str, tuple[str, ...]] = field(default_factory=dict)
    frame_offset: int = 0
    payload_offset: int = 0
    raw: bytes = b""

    @property
    def status(self) -> int:
        return self.status_code

    def get(self, name: str, default: str | None = None) -> str | None:
        values = self.metadata.get(name.lower())
        return values[0] if values else default

    def get_all(self, name: str) -> tuple[str, ...]:
        return self.metadata.get(name.lower(), ())


class ParseResult(NamedTuple):
    """Result of parsing one complete response or a fully fed framer."""

    messages: list[GrpcWebMessage]
    trailer: GrpcWebTrailer

    @property
    def status_code(self) -> int:
        return self.trailer.status_code


GrpcWebEvent = GrpcWebMessage | GrpcWebTrailer
