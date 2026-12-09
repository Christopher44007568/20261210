from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Iterator, Optional

from .api import KSDiffer
from .normalize import DEFAULT_MISSING_TOKENS, is_missing_value, parse_numeric_string
from .types import KSDiffResult


def iter_column_chunks(
    path: str,
    column: int,
    delimiter: str,
    chunk_size: int,
    missing_tokens: tuple[object, ...],
    skip_header: bool = True,
) -> Iterator[list[Any]]:
    if path == "-":
        handle = sys.stdin
        should_close = False
    else:
        handle = Path(path).open("r", encoding="utf-8", newline="")
        should_close = True

    buffer: list[Any] = []
    first_row = True
    try:
        reader = csv.reader(handle, delimiter=delimiter)
        for row in reader:
            is_first_row = first_row
            if first_row:
                first_row = False
            if column >= len(row):
                continue
            raw = row[column].strip()
            if is_missing_value(raw, missing_tokens):
                buffer.append(None)  # type: ignore[arg-type]
                continue
            parsed = parse_numeric_string(raw)
            if parsed is None:
                if is_first_row and skip_header:
                    continue
                raise ValueError(f"cannot parse numeric value {raw!r} in {path}")
            buffer.append(parsed)
            if len(buffer) >= chunk_size:
                yield buffer
                buffer = []
        if buffer:
            yield buffer
    finally:
        if should_close:
            handle.close()


def run_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ksdiff",
        description="Exact chunk-safe two-sample Kolmogorov-Smirnov test.",
    )
    parser.add_argument("group_a", help="CSV/TSV/text file for group A; '-' for stdin")
    parser.add_argument("group_b", help="CSV/TSV/text file for group B; '-' for stdin")
    parser.add_argument("--column-a", type=int, default=0, help="0-based column for A")
    parser.add_argument("--column-b", type=int, default=0, help="0-based column for B")
    parser.add_argument("--delimiter", default=",", help="CSV delimiter (use $'\\t' for TSV)")
    parser.add_argument("--chunk-size", type=int, default=100_000)
    parser.add_argument("--missing", action="append", default=None,
                        help="Additional missing token; may be repeated")
    parser.add_argument("--no-header", action="store_true",
                        help="Do not skip a non-numeric first row as a header")
    parser.add_argument("--header", action="store_true",
                        help="Skip a non-numeric first row even if numeric parsing would fail")
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--backend", choices=["auto", "native", "python"], default="auto")
    parser.add_argument("--no-pvalue", action="store_true")
    parser.add_argument("--json", action="store_true", help="Print JSON result")
    args = parser.parse_args(argv)

    missing_tokens = tuple(DEFAULT_MISSING_TOKENS) + tuple(args.missing or [])
    differ = KSDiffer(
        missing_values=missing_tokens,
        parse_numeric_strings=False,
        backend=args.backend,
        p_value=not args.no_pvalue,
        alpha=args.alpha,
    )
    for chunk in iter_column_chunks(
        args.group_a, args.column_a, args.delimiter, args.chunk_size,
        missing_tokens, skip_header=not args.no_header or args.header,
    ):
        differ.add_a(chunk)
    for chunk in iter_column_chunks(
        args.group_b, args.column_b, args.delimiter, args.chunk_size,
        missing_tokens, skip_header=not args.no_header or args.header,
    ):
        differ.add_b(chunk)

    result: KSDiffResult = differ.result()
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
        return 0

    print("Two-sample distribution difference (exact KS)")
    print(f"  statistic D        : {result.statistic!r}")
    print(f"  max difference x   : {result.location!r}")
    print(f"  direction at x     : {result.direction:+d} "
          "(+1 means F_A > F_B)")
    print(f"  D+ / D-           : {result.d_plus:.12g} / {result.d_minus:.12g}")
    print(f"  valid n A / B     : {result.n_a} / {result.n_b}")
    print(f"  missing A / B     : {result.missing_a} / {result.missing_b}")
    print(f"  status             : {result.status}")
    print(f"  backend            : {result.backend}")
    if result.p_value is not None:
        print(f"  asymptotic p-value : {result.p_value:.12g}")
        print(f"  significant @{args.alpha}: {result.significant}")
    return 0


def main() -> None:
    raise SystemExit(run_cli())
