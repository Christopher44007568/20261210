"""Throughput and fixed-memory gates for the PSI component.

The headline gate measures the public streaming update path
(``PSITracker.update_many``) on one million numeric values per round.  The
state-size check proves that bin state is a function of K only and does not
grow with the number of historical batches.
"""

from __future__ import annotations
import json
import os
import random
import resource
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bins import BinScheme
from .histogram import BinHistogram
from .tracker import PSI, PSITracker

THROUGHPUT_GATE_UPDATES_PER_SEC = 1_000_000
DEFAULT_ROWS = 1_000_000
DEFAULT_ROUNDS = 5
DEFAULT_N_BINS = 10


def make_benchmark_data(n_rows: int, seed: int = 20261210) -> list[float]:
    """Deterministic mix: normal body, exact edge-adjacent values and extremes."""
    rng = random.Random(seed)
    cuts = [-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    data: list[float] = []
    for i in range(n_rows):
        mode = i % 1000
        if mode == 0:
            data.append(float(cuts[i % len(cuts)]))          # exactly on a cut
        elif mode == 1:
            data.append(rng.choice(cuts) + 1e-12)             # boundary neighbor
        elif mode == 2:
            data.append(rng.choice([1e308, -1e308, float("inf"), float("-inf")]))
        elif mode == 3:
            data.append(rng.uniform(-50, 50))
        else:
            data.append(rng.gauss(0.0, 2.0))
    return data


def bench_update_loop(
    rows: int = DEFAULT_ROWS,
    rounds: int = DEFAULT_ROUNDS,
    n_bins: int = DEFAULT_N_BINS,
    seed: int = 20261210,
) -> dict[str, Any]:
    data = make_benchmark_data(rows, seed=seed)
    cuts = [-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    scheme = BinScheme.fixed(cuts, n_bins)
    rates: list[float] = []
    per_round: list[dict[str, Any]] = []
    for round_index in range(rounds):
        tracker = PSITracker(scheme, name="bench")
        start = time.perf_counter()
        assigned = tracker.update_many(data)
        elapsed = time.perf_counter() - start
        rate = rows / elapsed
        rates.append(rate)
        per_round.append(
            {
                "round": round_index,
                "rows": rows,
                "assigned": assigned,
                "seconds": elapsed,
                "updates_per_sec": rate,
                "counts_sum": tracker.current.total,
            }
        )
    return {
        "rows_per_round": rows,
        "rounds": rounds,
        "n_bins": n_bins,
        "rates_per_sec": rates,
        "median_updates_per_sec": statistics.median(rates),
        "best_updates_per_sec": max(rates),
        "min_updates_per_sec": min(rates),
        "per_round": per_round,
        "gate_updates_per_sec": THROUGHPUT_GATE_UPDATES_PER_SEC,
        "passed": statistics.median(rates) >= THROUGHPUT_GATE_UPDATES_PER_SEC,
    }


def bench_single_updates(n_updates: int = 200_000, n_bins: int = DEFAULT_N_BINS) -> dict[str, Any]:
    data = make_benchmark_data(n_updates, seed=7)
    scheme = BinScheme.fixed([-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0], n_bins)
    tracker = PSITracker(scheme, name="single")
    start = time.perf_counter()
    for value in data:
        tracker.update(value)
    elapsed = time.perf_counter() - start
    rate = n_updates / elapsed
    return {"n_updates": n_updates, "seconds": elapsed, "updates_per_sec": rate}


def bench_multi_feature(n_features: int = 16, rows: int = 500_000) -> dict[str, Any]:
    rng = random.Random(11)
    columns = {
        f"f_{j}": [rng.gauss(0.0, 1.0 + 0.1 * j) for _ in range(rows)]
        for j in range(n_features)
    }
    monitor = PSI(n_bins=10, strategy="quantile")
    fit_columns = {name: values[: rows // 2] for name, values in columns.items()}
    monitor.fit_baseline(fit_columns)
    current_columns = {name: values[rows // 2 :] for name, values in columns.items()}
    start = time.perf_counter()
    monitor.update_current(current_columns)
    elapsed = time.perf_counter() - start
    total_rows = n_features * (rows // 2)
    return {
        "n_features": n_features,
        "rows_per_feature": rows // 2,
        "feature_updates": total_rows,
        "seconds": elapsed,
        "feature_updates_per_sec": total_rows / elapsed,
        "state_size_bytes": monitor.state_size_bytes(),
    }


def memory_sweep(batch_sizes: tuple[int, ...] = (100,)) -> dict[str, Any]:
    """State size after 100 vs 10,000 batches must be identical."""
    scheme = BinScheme.fixed([-2.0, -1.0, 0.0, 1.0, 2.0], 6)
    rng = random.Random(3)
    measurements: dict[str, Any] = {}
    for n_batches in (100, 1_000, 10_000):
        hist = BinHistogram(scheme)
        for _ in range(n_batches):
            hist.add_many(rng.gauss(0.0, 1.0) for _ in range(64))
        measurements[str(n_batches)] = {
            "batches": n_batches,
            "samples": n_batches * 64,
            "state_size_bytes": hist.state_size_bytes(),
            "counts": list(hist.counts),
        }
    sizes = {v["state_size_bytes"] for v in measurements.values()}

    # Controlled comparison: the SAME total samples fed as 100 large batches
    # versus 10,000 tiny batches.  Only batch count differs.
    total_samples = 640_000
    controlled: dict[str, Any] = {}
    controlled_stream = [rng.gauss(0.0, 1.0) for _ in range(total_samples)]
    for n_batches, per_batch in ((100, total_samples // 100), (10_000, total_samples // 10_000)):
        hist = BinHistogram(scheme)
        for start in range(0, total_samples, per_batch):
            hist.add_many(controlled_stream[start : start + per_batch])
        controlled[str(n_batches)] = {
            "batches": n_batches,
            "samples_per_batch": per_batch,
            "total_samples": total_samples,
            "state_size_bytes": hist.state_size_bytes(),
            "counts": list(hist.counts),
        }
    controlled_sizes = {v["state_size_bytes"] for v in controlled.values()}
    return {
        "measurements": measurements,
        "distinct_state_sizes": sorted(sizes),
        "state_independent_of_batch_count": len(sizes) == 1,
        "controlled_same_total": controlled,
        "controlled_size_equal": len(controlled_sizes) == 1,
        "controlled_counts_equal": controlled["100"]["counts"] == controlled["10000"]["counts"],
        "rss_max_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


def run_all_benchmarks() -> dict[str, Any]:
    report: dict[str, Any] = {
        "tool": "psi.benchmark",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": os.sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "headline_update_loop": bench_update_loop(),
        # Measure the fixed-state sweep before the large multi-feature dataset
        # is allocated so ru_maxrss reflects the state check itself.
        "memory_sweep": memory_sweep(),
        "single_update_loop": bench_single_updates(),
        "multi_feature_update": bench_multi_feature(),
    }
    report["passed"] = bool(
        report["headline_update_loop"]["passed"]
        and report["memory_sweep"]["state_independent_of_batch_count"]
        and report["memory_sweep"]["controlled_size_equal"]
        and report["memory_sweep"]["controlled_counts_equal"]
    )
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="PSI component benchmarks")
    parser.add_argument("--json", default="artifacts/benchmark-report.json", help="output report path")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS)
    args = parser.parse_args(argv)

    report = run_all_benchmarks()
    if args.rows != DEFAULT_ROWS or args.rounds != DEFAULT_ROUNDS:
        report["headline_update_loop"] = bench_update_loop(args.rows, args.rounds)
        report["passed"] = report["headline_update_loop"]["passed"] and report["memory_sweep"][
            "state_independent_of_batch_count"
        ]
    path = Path(args.json)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    head = report["headline_update_loop"]
    print(
        f"median throughput {head['median_updates_per_sec']:,.0f} updates/s "
        f"(gate {head['gate_updates_per_sec']:,}) -> "
        f"{'PASS' if head['passed'] else 'FAIL'}"
    )
    print(f"memory invariant: {report['memory_sweep']['state_independent_of_batch_count']}")
    print(f"report written to {path}")
    return 0 if report["passed"] else 1
