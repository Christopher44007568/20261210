#!/usr/bin/env python3
"""Benchmark the incremental gRPC-Web framer.

The benchmark feeds repeated complete frames through arbitrary transport-sized
chunks.  It reports wire throughput, message rate, and the largest in-flight
message assembled by the default complete-message API.
"""

from __future__ import annotations

import argparse
import base64
import sys
import time
import zlib
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grpc_web_framer import GrpcWebFramer, encode_trailer_frame  # noqa: E402
from grpc_web_framer.models import GrpcWebMessage  # noqa: E402
from grpc_web_framer.codec import compress_message, encode_frame  # noqa: E402


def iter_chunks(
    unit: bytes,
    trailer: bytes,
    message_count: int,
    chunk_size: int,
    text: bool,
) -> Iterator[bytes]:
    if text:
        unit = base64.b64encode(unit)
        trailer = base64.b64encode(trailer)
    sources = [unit] * message_count + [trailer]
    for source in sources:
        for offset in range(0, len(source), chunk_size):
            yield source[offset:offset + chunk_size]


def run(args: argparse.Namespace) -> int:
    payload = bytes((index * 131 + 17) & 0xFF for index in range(args.message_size))
    if args.compress:
        unit = encode_frame(compress_message(payload, args.compression), compressed=True)
        expected_payload = payload
    else:
        unit = encode_frame(payload)
        expected_payload = payload
    trailer = encode_trailer_frame(status=0)

    target_bytes = args.total_mb * 1024 * 1024
    message_count = max(1, target_bytes // len(unit))
    framer = GrpcWebFramer(encoding="text" if args.text else "binary")
    messages_seen = 0
    checksum = 0
    wire_bytes = 0
    started = time.perf_counter()
    for chunk in iter_chunks(
        unit, trailer, message_count, args.chunk_size, args.text
    ):
        wire_bytes += len(chunk)
        for event in framer.feed(chunk):
            if isinstance(event, GrpcWebMessage):
                messages_seen += 1
                checksum = zlib.crc32(event.content, checksum)
                if args.verify and event.content != expected_payload:
                    raise RuntimeError("benchmark payload mismatch")
    trailer_result = framer.finish()
    elapsed = time.perf_counter() - started

    throughput_mib_s = wire_bytes / elapsed / (1024 * 1024)
    throughput_mb_s = wire_bytes / elapsed / 1_000_000
    print(
        f"encoding={'text' if args.text else 'binary'} "
        f"compress={args.compress}:{args.compression if args.compress else 'off'} "
        f"wire={wire_bytes / (1024 * 1024):.1f} MiB "
        f"messages={messages_seen} "
        f"chunk_size={args.chunk_size} "
        f"elapsed={elapsed:.3f}s "
        f"throughput={throughput_mb_s:.1f} MB/s "
        f"({throughput_mib_s:.1f} MiB/s) "
        f"msg/s={messages_seen / elapsed:,.0f} "
        f"crc32={checksum:08x} "
        f"status={trailer_result.status_code}"
    )
    if throughput_mb_s < args.require_mb_s:
        print(
            f"FAIL: throughput {throughput_mb_s:.1f} MB/s "
            f"< required {args.require_mb_s:.1f} MB/s",
            file=sys.stderr,
        )
        return 1
    print(f"PASS: throughput >= {args.require_mb_s:.0f} MB/s")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--total-mb", type=int, default=128)
    parser.add_argument("--message-size", type=int, default=16384)
    parser.add_argument("--chunk-size", type=int, default=4096)
    parser.add_argument("--text", action="store_true", help="benchmark base64 text mode")
    parser.add_argument("--compress", action="store_true")
    parser.add_argument(
        "--compression", choices=("gzip", "zlib", "raw"), default="gzip"
    )
    parser.add_argument("--verify", action="store_true", help="compare every message")
    parser.add_argument("--require-mb-s", type=float, default=0.0)
    return parser


def main() -> int:
    return run(build_parser().parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
