"""Command line interface: ``python -m psi benchmark|score|demo``."""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .benchmark import main as benchmark_main
from .tracker import PSI, psi_detail, psi_score


def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _cmd_score(args: argparse.Namespace) -> int:
    payload = _load_json(args.input) if args.input else json.loads(sys.stdin.read())
    if "baseline" not in payload or "current" not in payload:
        raise SystemExit("input JSON must contain 'baseline' and 'current'")
    baseline = payload["baseline"]
    current = payload["current"]
    n_bins = int(payload.get("n_bins", args.n_bins))
    strategy = payload.get("strategy", args.strategy)
    cuts = payload.get("cuts")
    policy = payload.get("zero_policy", "epsilon")

    if isinstance(baseline, dict) and isinstance(current, dict):
        schemes = None
        if cuts and isinstance(cuts, dict):
            from .bins import BinScheme

            schemes = {
                name: (
                    BinScheme.from_edges(edges, n_bins)
                    if len(edges) == n_bins + 1
                    else BinScheme.fixed(edges, n_bins)
                )
                for name, edges in cuts.items()
            }
        report = PSI(
            n_bins=n_bins,
            strategy=strategy,
            schemes=schemes,
            zero_policy=policy,
        )
        report.fit_baseline(baseline)
        report.update_current(current)
        result = report.report().to_dict()
    else:
        detail = psi_detail(
            baseline,
            current,
            n_bins=n_bins,
            strategy=strategy,
            cuts=cuts,
            zero_policy=policy,
        )
        result = detail.to_dict()

    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"report written to {args.output}")
    else:
        print(text)
    return 0


def _cmd_demo(_args: argparse.Namespace) -> int:
    import random

    rng = random.Random(42)
    base_age = [max(18.0, rng.gauss(35, 8)) for _ in range(2000)]
    cur_age = [max(18.0, rng.gauss(41, 9)) for _ in range(2000)]
    base_score = [rng.gauss(650, 60) for _ in range(2000)]
    cur_score = [rng.gauss(655, 62) for _ in range(2000)]
    base_const = [7.0] * 2000
    cur_const = [7.0 if i % 97 else 8.0 for i in range(2000)]

    monitor = PSI(n_bins=10, strategy="quantile")
    monitor.fit_baseline(
        {"age": base_age, "credit_score": base_score, "constant_flag": base_const}
    )
    for start in range(0, 2000, 250):
        monitor.update_current(
            {
                "age": cur_age[start : start + 250],
                "credit_score": cur_score[start : start + 250],
                "constant_flag": cur_const[start : start + 250],
            }
        )
    report = monitor.report()
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="psi", description="Population Stability Index component")
    sub = parser.add_subparsers(dest="command", required=True)

    p_score = sub.add_parser("score", help="score baseline vs current JSON data")
    p_score.add_argument("--input", help="JSON file (default: stdin)")
    p_score.add_argument("--output", help="write report JSON to this path")
    p_score.add_argument("--n-bins", type=int, default=10)
    p_score.add_argument("--strategy", choices=["quantile", "width"], default="quantile")
    p_score.set_defaults(func=_cmd_score)

    p_bench = sub.add_parser("benchmark", help="run throughput/memory gates")
    p_bench.add_argument("--json", default="artifacts/benchmark-report.json")
    p_bench.add_argument("--rows", type=int, default=1_000_000)
    p_bench.add_argument("--rounds", type=int, default=5)
    p_bench.set_defaults(func=lambda args: benchmark_main(
        ["--json", args.json, "--rows", str(args.rows), "--rounds", str(args.rounds)]
    ))

    p_demo = sub.add_parser("demo", help="run a deterministic multi-feature demo")
    p_demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
