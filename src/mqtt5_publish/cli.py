"""Command-line inspector for MQTT 5 PUBLISH byte streams."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import Mqtt5Error
from .parser import PublishStreamParser
from .native_binding import NativePublishParser, NativeLibraryUnavailable


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mqtt5-publish-inspect",
        description="Parse a binary MQTT 5 PUBLISH stream and print JSONL messages.",
    )
    parser.add_argument("input", type=Path, help="binary input file; use - for stdin")
    parser.add_argument("--chunk-size", type=int, default=0,
                        help="feed the file in fixed-size chunks (0 means one read)")
    parser.add_argument("--alias-maximum", type=int, default=65535,
                        help="negotiated Topic Alias Maximum (default: 65535)")
    parser.add_argument("--native", action="store_true",
                        help="use the compiled C11 parser core via ctypes")
    parser.add_argument("--summary", action="store_true",
                        help="print only count, byte count, and alias bindings")
    return parser


def _read_chunks(path: Path, chunk_size: int) -> Sequence[bytes]:
    if path is sys.stdin:
        if chunk_size <= 0:
            return [sys.stdin.buffer.read()]
        chunks: list[bytes] = []
        while True:
            chunk = sys.stdin.buffer.read(chunk_size)
            if not chunk:
                break
            chunks.append(chunk)
        return chunks
    if chunk_size <= 0:
        return [path.read_bytes()]
    chunks = []
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            chunks.append(chunk)
    return chunks


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        chunks = _read_chunks(args.input, args.chunk_size)
        if args.native:
            try:
                parser = NativePublishParser(topic_alias_maximum=args.alias_maximum)
            except NativeLibraryUnavailable as error:
                print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
                return 3
            messages: list = []
            for chunk in chunks:
                messages.extend(parser.feed(chunk))
            parser.eof()
        else:
            parser = PublishStreamParser(topic_alias_maximum=args.alias_maximum)
            messages = parser.feed_chunks(chunks)
            parser.eof()
    except Mqtt5Error as error:
        record = {"error": str(error), "offset": error.offset, "field": error.field,
                  "reason_code": error.reason_code}
        print(json.dumps(record, ensure_ascii=False), file=sys.stderr)
        return 2

    if args.summary:
        print(json.dumps({
            "messages": len(messages),
            "bytes_fed": parser.total_fed,
            "alias_bindings": parser.alias_bindings,
        }, ensure_ascii=False))
    else:
        for message in messages:
            print(json.dumps(message.to_dict(), ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
