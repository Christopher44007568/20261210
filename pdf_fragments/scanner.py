"""Streaming PDF-fragment parser: lexical body scan and commit rules."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from typing import Any, BinaryIO

from .errors import (
    ObjectHeaderError,
    StreamLengthMismatch,
    TruncatedFragment,
    UnsupportedLength,
)
from .graph import build_graph
from .model import ObjectRecord, ParseReport, Reference, StreamInfo, pdf_id
from .window import (
    DEFAULT_BLOCK_SIZE,
    PDF_WHITESPACE,
    ChunkReader,
    Window,
    consume_eol,
    find_header,
    read_alpha_token,
    read_digits,
    skip_whitespace_and_comments,
)


class BodyScan:
    """PDF-lexical scan of one object's structural (non-stream) bytes."""

    def __init__(self, window: Window) -> None:
        self.window = window
        self.references: list[Reference] = []
        self.saw_dict = False
        self.length_declared: int | None = None
        self.length_source = "missing"
        self.length_ref: tuple[int, int] | None = None
        self.length_offset: int | None = None
        self.int_value: int | None = None
        self.stream_span: tuple[int, int] | None = None
        self.endobj_span: tuple[int, int] | None = None

    def scan(self) -> "BodyScan":
        window = self.window
        while True:
            byte = window.peek()
            if byte == -1:
                raise TruncatedFragment(
                    "object body ended before the terminating endobj",
                    offset=window.absolute(),
                )
            if byte in PDF_WHITESPACE:
                window.next_byte()
                continue
            if byte == 0x25:  # '%' comment
                skip_whitespace_and_comments(window)
                continue
            if 48 <= byte <= 57:
                self._scan_number()
                continue
            if (65 <= byte <= 90) or (97 <= byte <= 122):
                token, start, end = read_alpha_token(window)
                self._handle_keyword(token, start, end)
                if self.stream_span is not None or self.endobj_span is not None:
                    return self
                continue
            if byte == 0x28:  # '(' literal string
                window.next_byte()
                self._skip_literal_string()
                continue
            if byte == 0x3C:  # '<' hex string or '<<' dictionary
                window.next_byte()
                if window.peek() == 0x3C:
                    window.next_byte()
                    self.saw_dict = True
                else:
                    self._skip_hex_string()
                continue
            if byte == 0x2F:  # '/' name
                self._scan_name()
                continue
            window.next_byte()

    def _handle_keyword(self, token: bytes, start: int, end: int) -> None:
        if token == b"endobj":
            self.endobj_span = (start, end)
        elif token == b"stream":
            self.stream_span = (start, end)

    def _skip_literal_string(self) -> None:
        window = self.window
        depth = 1
        while depth > 0:
            byte = window.next_byte()
            if byte == -1:
                raise TruncatedFragment(
                    "unterminated literal string inside object",
                    offset=window.absolute(),
                )
            if byte == 0x5C:  # backslash escape: skip escaped byte
                window.next_byte()
            elif byte == 0x28:
                depth += 1
            elif byte == 0x29:
                depth -= 1

    def _skip_hex_string(self) -> None:
        window = self.window
        while True:
            byte = window.next_byte()
            if byte == -1:
                raise TruncatedFragment(
                    "unterminated hex string inside object",
                    offset=window.absolute(),
                )
            if byte == 0x3E:
                return

    def _scan_name(self) -> None:
        window = self.window
        window.next_byte()  # consume '/'
        name = bytearray()
        while True:
            byte = window.peek()
            if byte == -1 or byte in PDF_WHITESPACE or byte in b"()<>[]{}/%":
                break
            window.next_byte()
            name.append(byte)
        if bytes(name) == b"Length":
            self._scan_length_value()

    def _scan_length_value(self) -> None:
        window = self.window
        skip_whitespace_and_comments(window)
        number = read_digits(window)
        if number is not None:
            value, start, _end = number
            skip_whitespace_and_comments(window)
            byte = window.peek()
            if 48 <= byte <= 57:
                generation = read_digits(window)[0]
                skip_whitespace_and_comments(window)
                token_byte = window.peek()
                if (65 <= token_byte <= 90) or (97 <= token_byte <= 122):
                    token, _rstart, _rend = read_alpha_token(window)
                    if token == b"R":
                        ref = Reference(number=value, generation=generation, offset=start)
                        self.length_source = "indirect"
                        self.length_ref = (ref.number, ref.generation)
                        self.length_offset = ref.offset
                        self.references.append(ref)
                        return
                raise UnsupportedLength(
                    "/Length looks like N G ... but is not an N G R reference",
                    offset=start,
                )
            self.length_declared = value
            self.length_source = "literal"
            return
        raise UnsupportedLength(
            "/Length is neither a literal integer nor an N G R reference",
            offset=window.absolute(),
        )

    def _try_read_ref(self) -> Reference | None:
        window = self.window
        first = read_digits(window)
        if first is None:
            return None
        number, start, _end = first
        skip_whitespace_and_comments(window)
        second = read_digits(window)
        if second is None:
            return None
        generation = second[0]
        skip_whitespace_and_comments(window)
        byte = window.peek()
        if not ((65 <= byte <= 90) or (97 <= byte <= 122)):
            return None
        token, _rstart, _rend = read_alpha_token(window)
        if token != b"R":
            return None
        return Reference(number=number, generation=generation, offset=start)

    def _scan_number(self) -> None:
        window = self.window
        number, start, _end = read_digits(window)
        skip_whitespace_and_comments(window)
        byte = window.peek()
        if not (48 <= byte <= 57):
            # Standalone number, e.g. the value body of an integer object.
            self.int_value = number
            return
        generation, _gstart, _gend = read_digits(window)
        skip_whitespace_and_comments(window)
        byte = window.peek()
        if not ((65 <= byte <= 90) or (97 <= byte <= 122)):
            return
        token, _start, _end = read_alpha_token(window)
        if token == b"R":
            self.references.append(
                Reference(number=number, generation=generation, offset=start)
            )


class Parser:
    """Streaming object parser over any binary file-like source."""

    def __init__(self, source: BinaryIO, block_size: int = DEFAULT_BLOCK_SIZE) -> None:
        self.window = Window(source, block_size=block_size)
        self.by_pdf_id: dict[str, ObjectRecord] = {}
        self.seq = 0

    def _gate(self) -> bool:
        """Reject obvious prose decoys that cannot start a PDF object."""
        skip_whitespace_and_comments(self.window)
        byte = self.window.peek()
        if byte == -1:
            return True  # the object parser reports truncation
        if byte >= 0x80:
            return False  # UTF-8 / high-byte prose immediately after header
        if byte in b")]}>":
            return False
        if (65 <= byte <= 90) or (97 <= byte <= 122):
            token, _start, _end = read_alpha_token(self.window)
            # A bare keyword can only start a PDF value as true/false/null;
            # anything else (e.g. "appears" in prose) is a header-like decoy.
            return token in (b"true", b"false", b"null")
        return True

    def next_object(self) -> ObjectRecord | None:
        match = find_header(self.window)
        if match is None:
            return None
        header_start = self.window.base + match.start()
        header_end = self.window.base + match.end()
        number = int(match.group(1))
        generation = int(match.group(2))
        self.window.pos = match.end()

        if not self._gate():
            return self.next_object()

        self.seq += 1
        record = self._parse_object(
            seq=self.seq,
            number=number,
            generation=generation,
            header_start=header_start,
            header_end=header_end,
        )
        self.by_pdf_id.setdefault(record.pdf_id, record)
        return record

    def objects(self) -> Iterator[ObjectRecord]:
        while True:
            record = self.next_object()
            if record is None:
                return
            yield record

    def parse(self, input_name: str = "<stream>") -> ParseReport:
        records = list(self.objects())
        graph = build_graph(records)
        stats: dict[str, Any] = {
            "block_size": self.window.block_size,
            "bytes_read": self.window.bytes_read,
            "max_window_bytes": self.window.max_window_bytes,
            "objects_committed": len(records),
        }
        return ParseReport(
            input_name=input_name,
            objects=records,
            graph=graph,
            stats=stats,
        )

    def _parse_object(
        self,
        *,
        seq: int,
        number: int,
        generation: int,
        header_start: int,
        header_end: int,
    ) -> ObjectRecord:
        identity = pdf_id(number, generation)
        scan = BodyScan(self.window).scan()

        if scan.endobj_span is not None and scan.stream_span is None:
            endobj_start, endobj_end = scan.endobj_span
            return ObjectRecord(
                seq=seq,
                number=number,
                generation=generation,
                start=header_start,
                end=endobj_end,
                header_start=header_start,
                header_end=header_end,
                endobj_start=endobj_start,
                endobj_end=endobj_end,
                kind="dict" if scan.saw_dict else "object",
                references=list(scan.references),
                int_value=scan.int_value,
            )

        if scan.stream_span is not None:
            return self._finish_stream(
                scan=scan,
                seq=seq,
                number=number,
                generation=generation,
                identity=identity,
                header_start=header_start,
                header_end=header_end,
            )

        raise TruncatedFragment(
            "object has neither endobj nor stream marker",
            offset=self.window.absolute(),
            object_id=identity,
        )

    def _resolve_length(self, scan: BodyScan, identity: str) -> tuple[int, str]:
        if scan.length_declared is not None:
            return scan.length_declared, scan.length_source
        if scan.length_ref is not None:
            target = self.by_pdf_id.get(pdf_id(*scan.length_ref))
            if target is not None and target.int_value is not None:
                return target.int_value, "indirect"
            raise UnsupportedLength(
                f"/Length references {pdf_id(*scan.length_ref)} which is not a "
                "previously committed integer object; the parser never guesses",
                offset=scan.length_offset,
                object_id=identity,
                details={"length_ref": list(scan.length_ref)},
            )
        raise UnsupportedLength(
            "stream object is missing a usable /Length declaration",
            object_id=identity,
            offset=self.window.absolute(),
        )

    def _finish_stream(
        self,
        *,
        scan: BodyScan,
        seq: int,
        number: int,
        generation: int,
        identity: str,
        header_start: int,
        header_end: int,
    ) -> ObjectRecord:
        window = self.window
        _keyword_start, stream_keyword_end = scan.stream_span or (0, 0)
        if window.absolute() != stream_keyword_end:
            window.pos += stream_keyword_end - window.absolute()

        consume_eol(window)
        data_start = window.absolute()
        declared, length_source = self._resolve_length(scan, identity)

        consumed = window.skip_bytes(declared)
        if consumed < declared:
            raise StreamLengthMismatch(
                f"declared /Length={declared} but only {consumed} stream payload "
                "bytes are available before end of input",
                offset=data_start,
                object_id=identity,
                details={
                    "declared": declared,
                    "actual": consumed,
                    "data_start": data_start,
                    "reason": "truncated",
                },
            )

        trailing_eol = consume_eol(window)
        expected_marker_offset = data_start + declared + trailing_eol
        marker_ok = window.ensure(9) and bytes(
            window.buf[window.pos : window.pos + 9]
        ) == b"endstream"
        if not marker_ok:
            preview = b""
            if window.pos < len(window.buf):
                preview = bytes(
                    window.buf[window.pos : min(len(window.buf), window.pos + 32)]
                )
            raise StreamLengthMismatch(
                f"declared /Length={declared} does not match the actual stream "
                f"bytes: expected endstream at offset {expected_marker_offset}, "
                f"found {preview!r}",
                offset=window.absolute(),
                object_id=identity,
                details={
                    "declared": declared,
                    "actual": None,
                    "data_start": data_start,
                    "expected_endstream_offset": expected_marker_offset,
                    "found_preview": preview[:32].decode("latin-1", "replace"),
                    "reason": "alignment",
                },
            )

        endstream_start = window.absolute()
        window.pos += 9
        endstream_end = window.absolute()

        skip_whitespace_and_comments(window)
        token, endobj_start, endobj_end = read_alpha_token(window)
        if token != b"endobj":
            raise ObjectHeaderError(
                f"expected endobj after endstream, found token {token!r}",
                offset=endobj_start,
                object_id=identity,
            )

        stream_info = StreamInfo(
            length_declared=declared,
            length_source=length_source,
            length_ref=scan.length_ref,
            data_start=data_start,
            data_end=data_start + declared,
            trailing_eol_bytes=trailing_eol,
            endstream_start=endstream_start,
            endstream_end=endstream_end,
        )
        return ObjectRecord(
            seq=seq,
            number=number,
            generation=generation,
            start=header_start,
            end=endobj_end,
            header_start=header_start,
            header_end=header_end,
            endobj_start=endobj_start,
            endobj_end=endobj_end,
            kind="stream",
            references=list(scan.references),
            stream=stream_info,
        )


def iter_objects(
    source: BinaryIO, block_size: int = DEFAULT_BLOCK_SIZE
) -> Iterator[ObjectRecord]:
    """Yield fully committed objects from a binary file-like source."""

    yield from Parser(source, block_size=block_size).objects()


def parse_stream(
    source: BinaryIO,
    *,
    input_name: str = "<stream>",
    block_size: int = DEFAULT_BLOCK_SIZE,
) -> ParseReport:
    """Parse any binary file-like object without loading it all."""

    return Parser(source, block_size=block_size).parse(input_name=input_name)


def parse_file(
    path: str | os.PathLike[str], block_size: int = DEFAULT_BLOCK_SIZE
) -> ParseReport:
    """Parse a file path with bounded-size buffered reads."""

    path_text = os.fspath(path)
    with open(path_text, "rb", buffering=block_size) as handle:
        return parse_stream(handle, input_name=path_text, block_size=block_size)


def parse_chunks(
    chunks: Iterable[bytes],
    *,
    input_name: str = "<chunks>",
    block_size: int = DEFAULT_BLOCK_SIZE,
) -> ParseReport:
    """Parse an iterable of network fragments (bytes chunks)."""

    return parse_stream(ChunkReader(chunks), input_name=input_name, block_size=block_size)
