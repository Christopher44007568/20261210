"""Command-line throughput and fixed-memory benchmark.

Examples
--------
python -m stream_autocorrelation.benchmark --n 200000
python -m stream_autocorrelation.benchmark --require-throughput 200000 \
    --output artifacts/benchmark-report.json
"""

from __future__ import annotations

import argparse
import json
import resource
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__, backend_name
from .estimator import StreamingPeriodEstimator
from .scenarios import long_run_values, sine_values


def _rss_kib() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def benchmark_update(
    n: int = 200_000,
    *,
    window_size: int = 4096,
    max_lag: int = 512,
    repeats: int = 3,
) -> dict[str, Any]:
    values = sine_values(n, period=37, amplitude=1.0, noise=0.05, seed=909)
    rates: list[float] = []
    elapsed: list[float] = []
    final_estimate: dict[str, Any] | None = None
    state_bytes = 0

    for _ in range(repeats):
        estimator = StreamingPeriodEstimator(
            window_size=window_size, max_lag=max_lag
        )
        start = time.perf_counter()
        for value in values:
            estimator.update(value)
        seconds = time.perf_counter() - start
        elapsed.append(seconds)
        rates.append(n / seconds)
        state_bytes = estimator.state_bytes()
        result = estimator.estimate()
        final_estimate = result.to_dict()

    return {
        "component": "stream-autocorrelation",
        "version": __version__,
        "backend": backend_name(),
        "n": n,
        "repeats": repeats,
        "window_size": window_size,
        "max_lag": max_lag,
        "update_seconds": elapsed,
        "update_rates_per_second": rates,
        "median_update_rate_per_second": statistics.median(rates),
        "min_update_rate_per_second": min(rates),
        "state_bytes_fixed": state_bytes,
        "process_max_rss_kib": _rss_kib(),
        "final_period": final_estimate.get("period") if final_estimate else None,
        "final_lag": final_estimate.get("lag") if final_estimate else None,
        "final_confidence": (
            final_estimate.get("confidence") if final_estimate else None
        ),
        "final_correlation": (
            final_estimate.get("correlation") if final_estimate else None
        ),
    }


def benchmark_long_run(
    n: int = 1_000_000,
    *,
    window_size: int = 4096,
    max_lag: int = 512,
) -> dict[str, Any]:
    estimator = StreamingPeriodEstimator(
        window_size=window_size, max_lag=max_lag
    )
    start = time.perf_counter()
    for value in long_run_values(n, period=37, noise=0.08):
        estimator.update(value)
    ingest_seconds = time.perf_counter() - start
    result = estimator.estimate()
    return {
        "n": n,
        "ingest_seconds": ingest_seconds,
        "ingest_rate_per_second": n / ingest_seconds,
        "state_bytes_fixed": estimator.state_bytes(),
        "sample_count": estimator.sample_count,
        "window_count": result.window_count,
        "period": result.period,
        "lag": result.lag,
        "confidence": result.confidence,
        "correlation": result.correlation,
        "process_max_rss_kib": _rss_kib(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=200_000)
    parser.add_argument("--window-size", type=int, default=4096)
    parser.add_argument("--max-lag", type=int, default=512)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--long-run-n", type=int, default=1_000_000)
    parser.add_argument(
        "--require-throughput",
        type=float,
        default=0.0,
        help="exit non-zero if median update rate is below this many records/s",
    )
    parser.add_argument("--output", type=str, default="")
    args = parser.parse_args(argv)

    report = benchmark_update(
        args.n,
        window_size=args.window_size,
        max_lag=args.max_lag,
        repeats=args.repeats,
    )
    report["long_run"] = benchmark_long_run(
        args.long_run_n,
        window_size=args.window_size,
        max_lag=args.max_lag,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    print(text)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")

    if (
        args.require_throughput
        and report["median_update_rate_per_second"] < args.require_throughput
    ):
        print(
            f"throughput gate failed: {report['median_update_rate_per_second']:.0f} "
            f"< {args.require_throughput:.0f} records/s",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
