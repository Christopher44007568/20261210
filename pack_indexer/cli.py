"""Command-line interface for the pack indexer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import PackIndexerError
from .repository import PackIndexer, IndexReport


def build_indexer(paths: Sequence[str]) -> PackIndexer:
    indexer = PackIndexer()
    for raw_path in paths:
        path = Path(raw_path)
        if path.is_dir():
            indexer.add_repository(path)
        else:
            indexer.add_pack_file(path, scope=True, include_siblings=True)
    if not indexer.packs:
        raise PackIndexerError(f"no pack files found: {', '.join(paths)}")
    return indexer


def render_jsonl(report: IndexReport) -> str:
    return "\n".join(
        json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True)
        for record in report.records
    )


def render_json(report: IndexReport) -> str:
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)


def render_table(report: IndexReport) -> str:
    header = (
        "order",
        "oid",
        "type",
        "pack_type",
        "decompressed_length",
        "object_length",
        "base_kind",
        "base",
    )
    lines = ["\t".join(header)]
    for record in report.records:
        lines.append(
            "\t".join(
                [
                    str(record.order),
                    record.oid,
                    record.type,
                    record.pack_type,
                    str(record.decompressed_length),
                    str(record.object_length),
                    record.base_kind or "",
                    record.base or "",
                ]
            )
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pack-index",
        description="Index Git pack objects and verify delta chains and trailing checksums.",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="path to a .pack/.idx file, a pack directory, or a Git repository",
    )
    parser.add_argument(
        "--format",
        choices=("jsonl", "json", "table"),
        default="jsonl",
        help="output format (default: jsonl)",
    )
    parser.add_argument("--output", "-o", help="write output to this file instead of stdout")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="append throughput and resource summary to stderr",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] in {"inspect", "index", "check"}:
        arguments = arguments[1:]

    parser = build_parser()
    args = parser.parse_args(arguments)

    try:
        indexer = build_indexer(args.paths)
        report = indexer.recover()
        if args.format == "jsonl":
            output = render_jsonl(report)
        elif args.format == "json":
            output = render_json(report)
        else:
            output = render_table(report)

        if args.output:
            Path(args.output).write_text(output + "\n", encoding="utf-8")
        else:
            sys.stdout.write(output + "\n")

        if args.summary:
            sys.stderr.write(
                f"objects={len(report.records)} "
                f"loaded_bytes={report.loaded_bytes} "
                f"elapsed={report.elapsed_seconds:.6f}s "
                f"throughput={report.throughput_mb_per_second:.2f} MB/s "
                f"max_object={report.max_object_length}\n"
            )
        return 0
    except (PackIndexerError, OSError, ValueError) as exc:
        sys.stderr.write(f"pack-index: error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
