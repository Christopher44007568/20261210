"""Command line interface for LOO residual analysis and benchmarking."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .benchmark import run_benchmark
from .detector import AGGREGATIONS, ZERO_SCALE_POLICIES, analyze_rows
from .io_utils import load_table, write_json_file


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m loo_residual",
        description="Weighted leave-one-out residual anomaly statistics.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser("check", help="analyze a JSON/CSV table")
    check.add_argument("--input", "-i", required=True, help="JSON or CSV input path")
    check.add_argument("--output", "-o", help="write JSON report to this path")
    check.add_argument("--threshold", type=float, default=3.0)
    check.add_argument("--aggregation", choices=list(AGGREGATIONS), default="max")
    check.add_argument(
        "--zero-scale-policy",
        choices=list(ZERO_SCALE_POLICIES),
        default="infinite",
    )
    check.add_argument("--regularization-floor", type=float, default=0.0)
    check.add_argument("--alert-quantile", type=float, default=None)
    check.add_argument(
        "--format", choices=("json", "summary"), default="json", help="stdout format"
    )

    benchmark = subparsers.add_parser("benchmark", help="run correctness and latency checks")
    benchmark.add_argument("--updates", type=int, default=3000)
    benchmark.add_argument("--features", type=int, default=64)
    benchmark.add_argument("--warmup", type=int, default=300)
    benchmark.add_argument("--batch-size", type=int, default=64)
    benchmark.add_argument("--json", dest="json_path", help="write JSON report here")
    return parser


def _run_check(args: argparse.Namespace) -> int:
    payload, feature_names = load_table(args.input)
    report = analyze_rows(
        payload,
        feature_names=feature_names,
        threshold=args.threshold,
        aggregation=args.aggregation,
        zero_scale_policy=args.zero_scale_policy,
        regularization_floor=args.regularization_floor,
        alert_quantile=args.alert_quantile,
    )
    if args.output:
        write_json_file(args.output, report.to_dict())
    if args.format == "summary":
        print(
            json.dumps(
                {
                    "input": str(args.input),
                    "n_samples": report.n_samples,
                    "n_features": report.n_features,
                    "n_alerts": report.n_alerts,
                    "alert_ids": report.alert_ids,
                    "ranking": report.ranking[:20],
                    "output": args.output,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(report.to_json())
    return 0


def _run_benchmark(args: argparse.Namespace) -> int:
    report = run_benchmark(
        updates=args.updates,
        features=args.features,
        warmup=args.warmup,
        batch_size=args.batch_size,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=True)
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(f"benchmark report written to {path}", file=sys.stderr)
    else:
        print(text)
    return 0 if report["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return _run_check(args)
    if args.command == "benchmark":
        return _run_benchmark(args)
    parser.error(f"unknown command: {args.command}")
    return 2
