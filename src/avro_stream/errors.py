"""Error types shared by the streaming and one-shot readers.

Every error carries ``offset``: the absolute byte position in the container
stream where the problem was detected.  The incremental reader and the
one-shot reader raise the very same exception types with the very same
offsets because they share one parsing engine.
"""


class AvroError(Exception):
    """Base class for all container parsing failures."""

    def __init__(self, message, offset=-1):
        super().__init__(message)
        self.message = message
        self.offset = offset

    def __str__(self):
        if self.offset < 0:
            return self.message
        return f"{self.message} (at byte {self.offset})"


class AvroFormatError(AvroError):
    """The bytes are structurally invalid for the Avro container format."""


class AvroTruncation(AvroError):
    """The stream ended while more bytes were required.

    ``offset`` is the absolute position of the first missing byte, i.e. the
    position at which a continuation of the stream would have to appear.
    """


class AvroCodecError(AvroError):
    """A block uses a codec this build cannot decode."""
