"""Low-level Avro binary decoding over a refillable byte window.

A :class:`Source` reads from a ``bytearray`` owned by the framing layer.
When the window is too short it asks the framing layer for more bytes via the
``provider`` callback.  The provider appends every already-queued chunk and
returns ``True`` if it added anything; when no chunk is available it raises
:class:`NeedData` (incremental mode) or the provider reports the stream as
finished, in which case the same shortage becomes
:class:`~avro_stream.errors.AvroTruncation` at the identical absolute offset.
Because a single read can drain every queued chunk, parsing stays linear and
never has to restart a partially completed step.
"""

import struct

from .errors import AvroFormatError, AvroTruncation


class NeedData(Exception):
    """Raised when no queued byte remains and more chunks are expected."""


_FLOAT = struct.Struct("<f")
_DOUBLE = struct.Struct("<d")


class Source:
    __slots__ = (
        "window",
        "base",
        "pos",
        "end",
        "provider",
        "finished",
        "_var_shift",
        "_var_result",
    )

    def __init__(self, window, base=0, provider=None, finished=False):
        self.window = window
        self.base = base
        self.pos = 0
        self.end = len(window)
        self.provider = provider
        self.finished = finished
        self._var_shift = 0
        self._var_result = 0

    def tell(self):
        return self.base + self.pos

    def reset(self, window, base):
        self.window = window
        self.base = base
        self.pos = 0
        self.end = len(window)

    def _ensure(self, count):
        if self.pos + count <= self.end:
            return
        if self.provider is None:
            if self.finished:
                raise AvroTruncation(
                    "unexpected end of stream", self.tell()
                )
            raise NeedData
        while self.pos + count > self.end:
            added = self.provider(self)
            self.end = len(self.window)
            if not added:
                if self.finished:
                    raise AvroTruncation(
                        "unexpected end of stream", self.tell()
                    )
                raise NeedData

    def read_byte(self):
        self._ensure(1)
        value = self.window[self.pos]
        self.pos += 1
        return value

    def read(self, count):
        self._ensure(count)
        chunk = bytes(self.window[self.pos:self.pos + count])
        self.pos += count
        return chunk

    def read_long(self):
        shift = self._var_shift
        result = self._var_result
        while True:
            self._ensure(1)
            byte = self.window[self.pos]
            self.pos += 1
            result |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                self._var_shift = 0
                self._var_result = 0
                break
            shift += 7
            self._var_shift = shift
            self._var_result = result
            if shift >= 64:
                raise AvroFormatError("long encoding too long", self.tell())
        return (result >> 1) ^ -(result & 1)

    def read_int(self):
        value = self.read_long()
        if value < -2147483648 or value > 2147483647:
            raise AvroFormatError("int out of range", self.tell())
        return value

    def read_float(self):
        return _FLOAT.unpack(self.read(4))[0]

    def read_double(self):
        return _DOUBLE.unpack(self.read(8))[0]

    def read_bytes(self):
        length = self.read_long()
        if length < 0:
            raise AvroFormatError("negative byte/string length", self.tell())
        return self.read(length)

    def read_string(self):
        raw = self.read_bytes()
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AvroFormatError(f"invalid UTF-8 string: {exc}", self.tell())
