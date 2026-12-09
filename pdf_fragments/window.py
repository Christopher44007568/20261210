"""Bounded rolling byte window and PDF token primitives."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import BinaryIO

DEFAULT_BLOCK_SIZE = 1 << 20  # 1 MiB: C-speed scans, small resident memory
HEADER_OVERLAP = 64

# PDF whitespace (PDF 1.7 table 1): NUL, TAB, LF, FF, CR, SPACE.
PDF_WHITESPACE = frozenset(b"\x00\t\n\f\r ")
# PDF delimiters.
PDF_DELIMITERS = frozenset(b"()<>[]{}/%")
HEADER_BOUNDARY = PDF_WHITESPACE | PDF_DELIMITERS

# ``N G obj`` with the obj keyword bounded by a non-identifier byte.
HEADER_RE = re.compile(
    rb"(\d{1,10})[ \t\n\r\f\x00]+(\d{1,6})[ \t\n\r\f\x00]+obj(?![0-9A-Za-z])"
)

_ALPHA = set(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_DIGIT = set(b"0123456789")


class Window:
    """A small rolling byte window over a binary source.

    The window keeps at most one block plus an overlap tail. Cursor advances
    only forward; consumed prefixes are compacted with C-level bytearray
    deletion. ``base`` is the absolute input offset of ``buf[0]``.
    """

    __slots__ = (
        "source",
        "block_size",
        "buf",
        "base",
        "pos",
        "source_pos",
        "eof",
        "max_window_bytes",
        "bytes_read",
    )

    def __init__(self, source: BinaryIO, block_size: int = DEFAULT_BLOCK_SIZE) -> None:
        self.source = source
        self.block_size = block_size
        self.buf = bytearray()
        self.base = 0
        self.pos = 0
        self.source_pos = 0
        self.eof = False
        self.max_window_bytes = 0
        self.bytes_read = 0

    def absolute(self) -> int:
        return self.base + self.pos

    def compact(self) -> None:
        if self.pos:
            del self.buf[: self.pos]
            self.base += self.pos
            self.pos = 0

    def refill(self) -> int:
        if self.eof:
            return 0
        chunk = self.source.read(self.block_size)
        if not chunk:
            self.eof = True
            return 0
        chunk = bytes(chunk)
        self.source_pos += len(chunk)
        self.bytes_read += len(chunk)
        self.buf.extend(chunk)
        if len(self.buf) > self.max_window_bytes:
            self.max_window_bytes = len(self.buf)
        return len(chunk)

    def ensure(self, count: int) -> bool:
        while len(self.buf) - self.pos < count:
            if not self.refill():
                return False
        return True

    def peek(self) -> int:
        if self.pos >= len(self.buf):
            if not self.refill():
                return -1
        return self.buf[self.pos]

    def next_byte(self) -> int:
        byte = self.peek()
        if byte != -1:
            self.pos += 1
        return byte

    def skip_bytes(self, count: int) -> int:
        """Consume up to ``count`` bytes from the cursor; return consumed."""
        done = 0
        while done < count:
            available = len(self.buf) - self.pos
            if available:
                take = min(available, count - done)
                self.pos += take
                done += take
                if self.pos >= self.block_size:
                    self.compact()
                continue
            if not self.refill():
                break
        return done


class ChunkReader:
    """File-like adapter for an iterable of network-sized byte chunks."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._iterator = iter(chunks)
        self._buffer = bytearray()

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            raise ValueError("pdf_fragments requires bounded reads")
        while len(self._buffer) < size:
            try:
                chunk = next(self._iterator)
            except StopIteration:
                break
            self._buffer.extend(chunk)
        if len(self._buffer) >= size:
            result = bytes(self._buffer[:size])
            del self._buffer[:size]
            return result
        result = bytes(self._buffer)
        self._buffer.clear()
        return result

    def close(self) -> None:
        return None


def consume_eol(window: Window) -> int:
    """Consume one PDF EOL (CRLF, LF or lone CR); return byte count."""
    first = window.peek()
    if first == 0x0D:
        window.next_byte()
        if window.peek() == 0x0A:
            window.next_byte()
            return 2
        return 1
    if first == 0x0A:
        window.next_byte()
        return 1
    return 0


def skip_whitespace_and_comments(window: Window) -> None:
    while True:
        byte = window.peek()
        if byte in PDF_WHITESPACE:
            window.next_byte()
        elif byte == 0x25:  # '%' comment to end of line
            window.next_byte()
            while True:
                comment_byte = window.next_byte()
                if comment_byte == -1 or comment_byte == 0x0A:
                    break
                if comment_byte == 0x0D and window.peek() == 0x0A:
                    window.next_byte()
                    break
        else:
            return


def read_digits(window: Window) -> tuple[int, int, int] | None:
    """Read a digit run at the cursor; return (value, start, end)."""
    start = window.absolute()
    digits = bytearray()
    while True:
        byte = window.peek()
        if byte not in _DIGIT:
            break
        window.next_byte()
        digits.append(byte)
    if not digits:
        return None
    return int(bytes(digits)), start, window.absolute()


def read_alpha_token(window: Window) -> tuple[bytes, int, int]:
    start = window.absolute()
    token = bytearray()
    while True:
        byte = window.peek()
        if byte not in _ALPHA:
            break
        window.next_byte()
        token.append(byte)
    return bytes(token), start, window.absolute()


def find_header(window: Window) -> re.Match[bytes] | None:
    """Locate the next plausible ``N G obj`` header from the cursor."""
    while True:
        if window.pos >= len(window.buf):
            window.compact()
            if window.refill() == 0:
                return None
            continue
        match = HEADER_RE.search(window.buf, window.pos)
        if match is not None:
            start = match.start()
            if start == 0 or window.buf[start - 1] in HEADER_BOUNDARY:
                window.pos = start
                return match
            window.pos = match.end()
            continue
        if window.eof:
            return None
        keep = min(HEADER_OVERLAP, len(window.buf) - window.pos)
        cut = len(window.buf) - keep
        if cut <= window.pos:
            if window.refill() == 0:
                return None
            continue
        window.pos = cut
        window.compact()
