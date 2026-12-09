"""Command line report generator for ``infostat``.

Examples
--------

::

    python3 -m infostat.cli records.jsonl
    printf 'a\\tb\\n' | python3 -m infostat.cli --format tsv
    python3 -m infostat.cli shard.jsonl --base 2 --missing-policy category

JSONL records are either ``{"x": ..., "y": ...}`` objects or ``[x, y]``
arrays; optional ``"count"`` weights are honored.  TSV/CSV input takes the
first two columns as ``x`` and ``y`` (values stay strings).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from .core import InformationStats


def _iter_jsonl(stream: TextIO):
    for line_number, raw_line in enumerate(stream, start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"line {line_number}: invalid JSON: {exc}") from exc
        if isinstance(record, dict):
            if "x" not in record or "y" not in record:
                raise ValueError(
                    f"line {line_number}: JSON object must contain 'x' and 'y' keys"
                )
            yield record["x"], record["y"], record.get("count", 1)
        elif isinstance(record, (list, tuple)) and len(record) >= 2:
            count = record[2] if len(record) >= 3 else 1
            yield record[0], record[1], count
        else:
            raise ValueError(f"line {line_number}: expected {{'x','y'}} or [x, y]")


def _iter_delimited(stream: TextIO, delimiter: str, has_header: bool):
    for line_number, raw_line in enumerate(stream, start=1):
        line = raw_line.rstrip("\n\r")
        if not line.strip():
            continue
        fields = line.split(delimiter)
        if len(fields) < 2:
            raise ValueError(f"line {line_number}: expected at least two columns")
        if has_header and line_number == 1:
            continue
        yield fields[0], fields[1], 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m infostat.cli",
        description="Estimate entropy and mutual information from (x, y) records.",
    )
    parser.add_argument("input", nargs="?", help="input file (default: stdin)")
    parser.add_argument(
        "--format",
        choices=("jsonl", "tsv", "csv"),
        default="jsonl",
        help="input format (default: jsonl)",
    )
    parser.add_argument("--base", default="nat", help="log base: nat, bit/log2, log10, or number")
    parser.add_argument(
        "--missing-policy",
        choices=("exclude", "category"),
        default="exclude",
        help="how to treat None/NaN/--missing-values (default: exclude)",
    )
    parser.add_argument(
        "--missing-values",
        default="",
        help="comma-separated extra missing labels (string form for TSV/JSON strings)",
    )
    parser.add_argument("--has-header", action="store_true", help="skip the first delimited line")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent (0 for compact)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    missing_values = [value for value in args.missing_values.split(",") if value != ""]
    try:
        base: Any = float(args.base)
    except ValueError:
        base = args.base
    stats = InformationStats(
        base=base,
        missing_policy=args.missing_policy,
        missing_values=missing_values,
    )

    if args.input:
        path = Path(args.input)
        stream: TextIO = path.open("r", encoding="utf-8")
        close_stream = True
    else:
        stream = sys.stdin
        close_stream = False
    try:
        if args.format == "jsonl":
            records = _iter_jsonl(stream)
            for x, y, count in records:
                stats.update(x, y, count)
        else:
            delimiter = "\t" if args.format == "tsv" else ","
            for x, y, _count in _iter_delimited(stream, delimiter, args.has_header):
                stats.update(x, y)
    except (OSError, ValueError) as exc:
        print(f"infostat: {exc}", file=sys.stderr)
        return 2
    finally:
        if close_stream:
            stream.close()

    report = stats.report()
    print(report.to_json(indent=args.indent if args.indent > 0 else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
