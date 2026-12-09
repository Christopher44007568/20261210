"""Command-line interface for the reproducible permutation tester."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .engine import permutation_test
from .errors import PermutationTestError
from .quantile import quantile


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="permutation-tester",
        description="Reproducible fixed-seed permutation tests with shards and early stopping.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run a two-group permutation test")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", help="CSV file with value/group columns")
    source.add_argument("--groups-json", help="JSON object mapping group names to numeric arrays")
    run.add_argument("--value-column", default="value")
    run.add_argument("--group-column", default="group")
    run.add_argument("--seed", type=int, default=20261210)
    run.add_argument("-B", "--permutations", type=int, default=10_000)
    run.add_argument("--alternative", choices=("two-sided", "greater", "less"), default="two-sided")
    run.add_argument("--workers", type=int, default=1)
    run.add_argument("--shard-count", type=int, default=None)
    run.add_argument("--shard-size", type=int, default=None)
    run.add_argument("--confidence", type=float, default=0.95)
    run.add_argument(
        "--ci-method",
        choices=("wilson", "clopper_pearson", "none"),
        default="wilson",
    )
    run.add_argument("--quantile-method", default="linear")
    run.add_argument("--keep-distribution", action="store_true")
    run.add_argument("--exhaustive", action="store_true")
    run.add_argument("--no-plus-one", action="store_true")
    run.add_argument("--early-stop", action="store_true", help="enable deterministic shard-boundary stopping")
    run.add_argument("--early-mode", choices=("precision", "significance"), default="precision")
    run.add_argument("--min-permutations", type=int, default=200)
    run.add_argument("--target-half-width", type=float, default=0.01)
    run.add_argument("--alpha", type=float, default=0.05)
    run.add_argument("--output", help="write JSON result to this path instead of stdout only")

    q = subparsers.add_parser("quantile", help="compute a deterministic quantile of whitespace/CSV numbers")
    q.add_argument("--file", required=True)
    q.add_argument("-q", "--quantile", type=float, default=0.95)
    q.add_argument("--method", default="linear")
    return parser


def _load_csv_groups(path: Path, value_column: str, group_column: str) -> dict[str, list[float]]:
    groups: dict[str, list[float]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or value_column not in reader.fieldnames or group_column not in reader.fieldnames:
            raise PermutationTestError(
                f"CSV must contain {value_column!r} and {group_column!r} columns; found {reader.fieldnames}"
            )
        for line_number, row in enumerate(reader, start=2):
            label = row[group_column]
            if label is None or label == "":
                raise PermutationTestError(f"line {line_number}: empty group label")
            try:
                value = float(row[value_column])
            except (TypeError, ValueError) as exc:
                raise PermutationTestError(f"line {line_number}: non-numeric value {row[value_column]!r}") from exc
            groups.setdefault(label, []).append(value)
    return groups


def _load_number_file(path: Path) -> list[float]:
    values: list[float] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        for token in line.replace(",", " ").split():
            values.append(float(token))
    return values


def _early_config(args: argparse.Namespace) -> dict[str, Any] | None:
    if not args.early_stop:
        return None
    return {
        "mode": args.early_mode,
        "min_permutations": args.min_permutations,
        "target_half_width": args.target_half_width,
        "alpha": args.alpha,
        "confidence": args.confidence,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "quantile":
            value = quantile(_load_number_file(Path(args.file)), args.quantile, args.method)
            print(repr(value))
            return 0

        if args.groups_json:
            groups = json.loads(Path(args.groups_json).read_text(encoding="utf-8")) if Path(args.groups_json).exists() else json.loads(args.groups_json)
            if not isinstance(groups, dict):
                raise PermutationTestError("--groups-json must contain a JSON object")
        else:
            groups = _load_csv_groups(Path(args.csv), args.value_column, args.group_column)

        result = permutation_test(
            groups=groups,
            alternative=args.alternative,
            n_permutations=args.permutations,
            seed=args.seed,
            workers=args.workers,
            shard_count=args.shard_count,
            shard_size=args.shard_size,
            early_stop=_early_config(args),
            confidence_level=args.confidence,
            ci_method=args.ci_method,
            keep_distribution=args.keep_distribution,
            plus_one=not args.no_plus_one,
            quantile_method=args.quantile_method,
            exhaustive=args.exhaustive,
        )
        payload = result.to_json(indent=2)
        if args.output:
            output_path = Path(args.output)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(payload + "\n", encoding="utf-8")
        print(payload)
        return 0
    except (PermutationTestError, json.JSONDecodeError, OSError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
