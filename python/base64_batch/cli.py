"""Command-line batch entry point for the Rust Base64 component."""

from __future__ import annotations

import argparse
import base64 as python_base64
import sys
from pathlib import Path
from typing import Sequence

from ._native import Base64BatchError, decode as rust_decode, encode as rust_encode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python batch_base64.py",
        description="Batch Base64 encode/decode backed by the Rust base64_batch kernel.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_io_arguments(command_parser: argparse.ArgumentParser) -> None:
        command_parser.add_argument("paths", nargs="*", help="Input files; '-' means stdin")
        command_parser.add_argument("-i", "--input", action="append", default=[], help="Additional input file")
        command_parser.add_argument("--input-dir", help="Directory containing batch input files")
        command_parser.add_argument("--pattern", default="*", help="Glob pattern for --input-dir (default: *)")
        command_parser.add_argument("-o", "--output", help="Output file for one input ('-' means stdout)")
        command_parser.add_argument("-d", "--output-dir", help="Output directory for a file batch")
        command_parser.add_argument(
            "--backend",
            choices=["native", "stdlib"],
            default="native",
            help="Use the Rust ctypes kernel (default) or Python's stdlib reference",
        )
        command_parser.add_argument(
            "--variant",
            choices=["standard", "url"],
            default="standard",
            help="Base64 alphabet (default: standard)",
        )

    encode_parser = subparsers.add_parser("encode", help="Encode bytes to Base64")
    add_io_arguments(encode_parser)
    encode_parser.add_argument(
        "--padded", dest="padded", action="store_true", default=True, help="Emit canonical '=' padding"
    )
    encode_parser.add_argument(
        "--no-padding", dest="padded", action="store_false", help="Omit padding"
    )

    decode_parser = subparsers.add_parser("decode", help="Decode Base64 to bytes")
    add_io_arguments(decode_parser)
    decode_parser.add_argument(
        "--padding",
        choices=["required", "allow-missing"],
        default="allow-missing",
        help="Whether unpadded length-2/3 tails are accepted (default: allow-missing)",
    )
    decode_parser.add_argument(
        "--tail",
        choices=["strict", "lenient"],
        default="strict",
        help="Reject nonzero unused tail bits (default: strict)",
    )
    return parser


def collect_paths(args: argparse.Namespace) -> list[Path]:
    paths = [Path(value) for value in [*args.paths, *args.input]]
    if args.input_dir:
        directory = Path(args.input_dir)
        if not directory.is_dir():
            raise FileNotFoundError(f"input directory does not exist: {directory}")
        paths.extend(
            sorted(path for path in directory.iterdir() if path.is_file() and path.match(args.pattern))
        )
    return paths


def read_input(path: Path) -> bytes:
    if str(path) == "-":
        return sys.stdin.buffer.read()
    return path.read_bytes()


def write_output(path: str | Path | None, data: bytes) -> None:
    if path is None or str(path) == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return
    output_path = Path(path)
    if output_path.parent and str(output_path.parent) != ".":
        output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(data)


def output_name_for(input_path: Path, command: str) -> str:
    file_name = input_path.name if str(input_path) != "-" else "stdin"
    if command == "encode":
        return f"{file_name}.b64"
    if file_name.endswith(".b64url"):
        return file_name[: -len(".b64url")]
    if file_name.endswith(".b64"):
        return file_name[: -len(".b64")]
    return f"{file_name}.decoded"


def process_bytes(command: str, data: bytes, args: argparse.Namespace) -> bytes:
    if args.backend == "native":
        if command == "encode":
            return rust_encode(data, variant=args.variant, padded=args.padded)
        return rust_decode(
            data,
            variant=args.variant,
            padding=args.padding,
            tail=args.tail,
        )

    if command == "encode":
        encoded = (
            python_base64.urlsafe_b64encode(data)
            if args.variant == "url"
            else python_base64.b64encode(data)
        )
        return encoded if args.padded else encoded.rstrip(b"=")

    decoded_input = data
    if args.variant == "url":
        decoded_input = data.translate(bytes.maketrans(b"-_", b"+/"))
    return python_base64.b64decode(decoded_input, validate=True)


def run_batch(args: argparse.Namespace, paths: Sequence[Path]) -> int:
    if not args.output_dir:
        print("error: multiple input files require --output-dir", file=sys.stderr)
        return 2
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    failures = 0
    for input_path in paths:
        try:
            data = read_input(input_path)
            result = process_bytes(args.command, data, args)
            output_path = output_dir / output_name_for(input_path, args.command)
            write_output(output_path, result)
            print(f"OK {input_path} -> {output_path}", file=sys.stderr)
        except (Base64BatchError, OSError, ValueError) as error:
            failures += 1
            print(f"FAIL {input_path}: {error}", file=sys.stderr)

    if failures:
        print(f"batch finished with {failures} failure(s)", file=sys.stderr)
        return 1
    print(f"batch complete: {len(paths)} file(s)", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        paths = collect_paths(args)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    try:
        if not paths:
            data = sys.stdin.buffer.read()
            result = process_bytes(args.command, data, args)
            write_output(args.output, result)
            return 0

        if args.output_dir:
            return run_batch(args, paths)

        if len(paths) > 1:
            print("error: multiple input files require --output-dir", file=sys.stderr)
            return 2

        input_path = paths[0]
        data = read_input(input_path)
        result = process_bytes(args.command, data, args)
        write_output(args.output, result)
        return 0
    except Base64BatchError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
