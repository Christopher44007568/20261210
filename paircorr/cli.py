"""Command line interface: ``python -m paircorr.cli matrix ...``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from . import __version__
from .io import read_table
from .workers import run_shards
from .core import CorrelationAccumulator


def _parse_missing(values: Optional[Sequence[str]]) -> list[float]:
    if not values:
        return []
    sentinels: list[float] = []
    for item in values:
        for piece in item.split(","):
            piece = piece.strip()
            if piece:
                sentinels.append(float(piece))
    return sentinels


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paircorr",
        description="Pairwise-missing correlation matrix statistics (pairwise deletion).",
    )
    parser.add_argument("--version", action="version", version=f"paircorr {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    matrix = sub.add_parser("matrix", help="Compute the correlation matrix for a table file.")
    matrix.add_argument("input", help="Path to .csv/.tsv/.json/.jsonl file (use - for stdin).")
    matrix.add_argument("--format", choices=["auto", "csv", "tsv", "json", "jsonl"], default="auto")
    matrix.add_argument("--variables", help="Comma-separated variable names/order override.")
    matrix.add_argument("--missing", action="append", default=[],
                        help="Numeric missing sentinel(s), e.g. --missing -999 (repeatable).")
    matrix.add_argument("--workers", type=int, default=1,
                        help="Number of worker processes for sharded accumulation (default 1).")
    matrix.add_argument("--shards", type=int, default=None, help="Number of shards (default: workers).")
    matrix.add_argument("--backend", choices=["native", "python"], default=None)
    matrix.add_argument("--no-header", action="store_true", help="CSV/TSV has no header row.")
    matrix.add_argument("--out", help="Write JSON report to this path instead of stdout.")
    matrix.add_argument("--pretty", action="store_true", help="Pretty-print JSON to stdout.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "matrix":  # pragma: no cover - argparse enforces
        parser.error(f"unknown command {args.command!r}")

    variables = [name.strip() for name in args.variables.split(",") if name.strip()] if args.variables else None
    missing = _parse_missing(args.missing)

    if args.input == "-":
        import tempfile
        data = sys.stdin.buffer.read()
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        try:
            names, rows = read_table(
                tmp_path, fmt="csv", variables=variables,
                missing_values=missing, has_header=not args.no_header,
            )
        finally:
            Path(tmp_path).unlink(missing_ok=True)
    else:
        names, rows = read_table(
            args.input, fmt=args.format, variables=variables,
            missing_values=missing, has_header=not args.no_header,
        )

    if args.workers and args.workers > 1:
        report = run_shards(
            rows, names, workers=args.workers, shard_count=args.shards,
            missing_values=missing, backend=args.backend,
        )
    else:
        acc = CorrelationAccumulator(
            names, missing_values=missing, backend=args.backend
        )
        acc.update_batch(rows)
        report = acc.report()

    payload = report.to_dict()
    text = json.dumps(payload, indent=2 if args.pretty or args.out else None, allow_nan=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {out_path} ({len(rows)} rows, {len(names)} variables, backend={report.backend})")
    else:
        print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
