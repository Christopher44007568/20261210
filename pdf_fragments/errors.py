"""Typed errors for the streaming PDF-fragment parser.

Every failure that the task asks to be reported explicitly carries a stable
``code`` so callers (and verification scripts) can branch on it without
matching human-readable text.
"""

from __future__ import annotations

from typing import Any


class PdfFragmentError(Exception):
    """Base class for all parser failures."""

    code = "PDF_FRAGMENT_ERROR"

    def __init__(
        self,
        message: str,
        *,
        offset: int | None = None,
        object_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.offset = offset
        self.object_id = object_id
        self.details: dict[str, Any] = dict(details or {})

    def __str__(self) -> str:
        location = ""
        if self.object_id is not None:
            location += f" object {self.object_id}"
        if self.offset is not None:
            location += f" at byte offset {self.offset}"
        return f"[{self.code}]{location}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "offset": self.offset,
            "object_id": self.object_id,
            "details": self.details,
        }


class ObjectHeaderError(PdfFragmentError):
    """A candidate object header is present but the object is malformed."""

    code = "OBJECT_HEADER_INVALID"


class StreamLengthMismatch(PdfFragmentError):
    """Declared ``/Length`` does not match the actual stream byte span.

    Raised both when the declared length is larger than the bytes available
    (truncated stream) and when the bytes following the declared payload do
    not align with the optional end-of-line plus ``endstream`` marker.
    """

    code = "STREAM_LENGTH_MISMATCH"


class TruncatedFragment(PdfFragmentError):
    """A plausible object runs past the end of the input."""

    code = "FRAGMENT_TRUNCATED"


class UnsupportedLength(PdfFragmentError):
    """A ``/Length`` value cannot be used for length-driven skipping."""

    code = "UNSUPPORTED_LENGTH"


class InputReadError(PdfFragmentError):
    """The underlying byte source failed while reading."""

    code = "INPUT_READ_ERROR"
