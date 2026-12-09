"""Command-line helper for inspecting gRPC-Web response streams."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .errors import GrpcWebFramerError
from .framer import GrpcWebFramer
from .models import GrpcWebMessage


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m grpc_web_framer.cli",
        description="Parse a binary or base64-text gRPC-Web response stream.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="response file; omitted or '-' reads standard input",
    )
    parser.add_argument(
        "--encoding",
        choices=("binary", "text", "auto"),
        default="binary",
        help="wire encoding (default: binary application/grpc-web+proto)",
    )
    parser.add_argument("--chunk-size", type=int, default=65536)
    parser.add_argument(
        "--write-messages-dir",
        type=Path,
        help="write each decompressed message as 000001.bin, ...",
    )
    return parser


def _summary(
    *,
    input_path: str,
    encoding: str,
    input_bytes: int,
    message_count: int,
    digest: hashlib._Hash,
    trailer: Any,
) -> dict[str, Any]:
    return {
        "input": input_path,
        "encoding": encoding,
        "input_bytes": input_bytes,
        "message_count": message_count,
        "message_sha256_concat": digest.hexdigest(),
        "grpc_status": trailer.status_code,
        "grpc_message": trailer.grpc_message,
        "trailer_frame_offset": trailer.frame_offset,
        "trailer_metadata": {
            name: list(values) for name, values in trailer.metadata.items()
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.chunk_size <= 0:
        print("--chunk-size must be positive", file=sys.stderr)
        return 2

    if args.input and args.input != "-":
        input_handle = Path(args.input).open("rb")
        input_name = args.input
    else:
        input_handle = sys.stdin.buffer
        input_name = "<stdin>"

    if args.write_messages_dir is not None:
        args.write_messages_dir.mkdir(parents=True, exist_ok=True)

    framer = GrpcWebFramer(encoding=args.encoding)
    message_count = 0
    input_bytes = 0
    digest = hashlib.sha256()
    try:
        while True:
            chunk = input_handle.read(args.chunk_size)
            if not chunk:
                break
            input_bytes += len(chunk)
            for event in framer.feed(chunk):
                if isinstance(event, GrpcWebMessage):
                    message_count += 1
                    digest.update(event.content)
                    if args.write_messages_dir is not None:
                        destination = args.write_messages_dir / f"{message_count:06d}.bin"
                        destination.write_bytes(event.content)
        trailer = framer.finish()
    except GrpcWebFramerError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(exc),
                    "reason": exc.reason,
                    "offset": exc.offset,
                    "raw_offset": exc.raw_offset,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
    finally:
        if args.input and args.input != "-":
            input_handle.close()

    summary = _summary(
        input_path=input_name,
        encoding=framer.encoding,
        input_bytes=input_bytes,
        message_count=message_count,
        digest=digest,
        trailer=trailer,
    )
    print(json.dumps({"ok": True, **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
