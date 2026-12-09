"""Command line interface: ``python -m pdf_fragments INPUT``."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from typing import Sequence

from . import __version__
from .errors import PdfFragmentError
from .fixture import build_adversarial_fragment
from .scanner import DEFAULT_BLOCK_SIZE, parse_file

EXIT_OK = 0
EXIT_PARSE_ERROR = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-fragments",
        description=(
            "Stream-parse network-captured PDF fragments: stable object ids, "
            "byte ranges and reference graph, with /Length enforcement."
        ),
    )
    parser.add_argument("input", nargs="?", help="PDF fragment file to parse")
    parser.add_argument(
        "--output", "-o", help="write the JSON report here (atomic replace)"
    )
    parser.add_argument(
        "--format", choices=("json", "ndjson"), default="json",
        help="report format (default: json)",
    )
    parser.add_argument("--compact", action="store_true", help="compact JSON")
    parser.add_argument(
        "--block-size", type=int, default=DEFAULT_BLOCK_SIZE,
        help="streaming read block size in bytes (default: 1048576)",
    )
    parser.add_argument(
        "--benchmark", action="store_true",
        help="run the throughput/resource benchmark instead of parsing INPUT",
    )
    parser.add_argument("--size-mb", type=float, default=128.0)
    parser.add_argument("--object-count", type=int, default=4000)
    parser.add_argument("--big-stream-mb", type=float, default=16.0)
    parser.add_argument("--bench-json", action="store_true", help="benchmark as JSON")
    parser.add_argument(
        "--selftest", action="store_true",
        help="run a small built-in adversarial smoke check",
    )
    parser.add_argument("--version", action="version", version=f"pdf-fragments {__version__}")
    return parser


def atomic_write_text(path: str, text: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=".pdf-fragments-", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def run_selftest() -> int:
    fixture = build_adversarial_fragment()
    import io

    from .scanner import parse_stream

    report = parse_stream(
        io.BytesIO(fixture.data), input_name="<selftest>", block_size=4096
    )
    expected_count = len(fixture.objects)
    if len(report.objects) != expected_count:
        print(
            f"selftest FAIL: object count {len(report.objects)} != {expected_count}",
            file=sys.stderr,
        )
        return EXIT_PARSE_ERROR
    actual_edges = [(edge["from"], edge["to"]) for edge in report.graph.edges]
    if actual_edges != fixture.expected_edges:
        print("selftest FAIL: reference graph mismatch", file=sys.stderr)
        print(f"  expected: {fixture.expected_edges}", file=sys.stderr)
        print(f"  actual:   {actual_edges}", file=sys.stderr)
        return EXIT_PARSE_ERROR
    print(
        f"selftest OK: {len(report.objects)} objects, "
        f"{len(report.graph.edges)} edges, "
        f"{len(report.graph.unresolved)} unresolved"
    )
    return EXIT_OK


def run_benchmark(args: argparse.Namespace) -> int:
    from .benchmark import run_benchmark as execute

    result = execute(
        size_mb=args.size_mb,
        object_count=args.object_count,
        big_stream_mb=args.big_stream_mb,
        as_json=args.bench_json,
    )
    return EXIT_OK if result["thresholds_passed"] else EXIT_PARSE_ERROR


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()
    if args.benchmark:
        return run_benchmark(args)
    if not args.input:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    if args.block_size < 64:
        print("pdf-fragments: --block-size must be >= 64", file=sys.stderr)
        return EXIT_USAGE

    try:
        if args.input == "-":
            from .scanner import parse_stream

            report = parse_stream(
                sys.stdin.buffer, input_name="<stdin>", block_size=args.block_size
            )
        else:
            report = parse_file(args.input, block_size=args.block_size)
    except PdfFragmentError as exc:
        print(f"pdf-fragments: error[{exc.code}] {exc}", file=sys.stderr)
        return EXIT_PARSE_ERROR
    except OSError as exc:
        print(f"pdf-fragments: cannot read {args.input}: {exc}", file=sys.stderr)
        return EXIT_USAGE

    if args.format == "ndjson":
        text = report.to_ndjson()
    else:
        text = json.dumps(
            report.to_dict(),
            ensure_ascii=False,
            indent=None if args.compact else 2,
        )
        text += "\n"

    if args.output:
        try:
            atomic_write_text(args.output, text)
        except OSError as exc:
            print(f"pdf-fragments: cannot write {args.output}: {exc}", file=sys.stderr)
            return EXIT_USAGE
    else:
        sys.stdout.write(text)
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
