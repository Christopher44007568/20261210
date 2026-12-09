"""Throughput and memory benchmarks with reproducible seeded workloads.

Run::

    python3 -m paircorr.benchmark            # print + write artifacts report
    python3 -m paircorr.benchmark --check    # also enforce hard gates
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import resource
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import __version__, backend_name
from .core import CorrelationAccumulator, pair_count

REPO_ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = REPO_ROOT / "artifacts"

THROUGHPUT_GATE_UPDATES_PER_SEC = 200_000.0
MEMORY_RECORD_RATIO_GATE = 1.2


def make_rows(
    variables: int,
    n_rows: int,
    *,
    seed: int = 20261210,
    missing_fraction: float = 0.0,
    scale_regimes: bool = False,
) -> list[list[Optional[float]]]:
    """Generate deterministic correlated-ish rows with optional missingness."""
    rng = random.Random(seed + variables * 7919 + n_rows)
    rows: list[list[Optional[float]]] = []
    for t in range(n_rows):
        regime_scale = 1.0
        regime_offset = 0.0
        if scale_regimes:
            regime = t // max(1, n_rows // 3)
            regime_scale = (1.0, 1e3, 1e-3)[regime % 3]
            regime_offset = (0.0, 1e9, -1e6)[regime % 3]
        common = rng.gauss(0.0, 1.0)
        row: list[Optional[float]] = []
        for i in range(variables):
            if missing_fraction > 0.0 and rng.random() < missing_fraction:
                row.append(None)
                continue
            value = common + 0.35 * rng.gauss(0.0, 1.0) + 0.1 * i
            row.append(regime_offset + regime_scale * value)
        rows.append(row)
    return rows


def bench_update_loop(
    variables: int,
    n_rows: int,
    rounds: int = 3,
    *,
    missing_fraction: float = 0.0,
    backend: Optional[str] = None,
    seed: int = 20261210,
) -> dict[str, Any]:
    rows = make_rows(variables, n_rows, seed=seed, missing_fraction=missing_fraction)
    # Warmup / code-path stability.
    warm = CorrelationAccumulator(n_variables=variables, backend=backend)
    warm.update(rows[0])
    rates: list[float] = []
    for _ in range(rounds):
        acc = CorrelationAccumulator(n_variables=variables, backend=backend)
        started = time.perf_counter()
        for row in rows:
            acc.update(row)
        elapsed = time.perf_counter() - started
        rates.append(n_rows / elapsed)
    return {
        "variables": variables,
        "rows_per_round": n_rows,
        "rounds": rounds,
        "missing_fraction": missing_fraction,
        "backend": backend_name() if backend is None else backend,
        "rates_per_sec": [round(rate, 1) for rate in rates],
        "median_updates_per_sec": round(statistics.median(rates), 1),
        "best_updates_per_sec": round(max(rates), 1),
        "min_updates_per_sec": round(min(rates), 1),
    }


def bench_batch(
    variables: int, n_rows: int, rounds: int = 3, *, missing_fraction: float = 0.0
) -> dict[str, Any]:
    rows = make_rows(variables, n_rows, missing_fraction=missing_fraction)
    rates: list[float] = []
    for _ in range(rounds):
        acc = CorrelationAccumulator(n_variables=variables)
        started = time.perf_counter()
        acc.update_batch(rows)
        elapsed = time.perf_counter() - started
        rates.append(n_rows / elapsed)
    return {
        "variables": variables,
        "rows_per_round": n_rows,
        "median_batch_rows_per_sec": round(statistics.median(rates), 1),
        "rates_per_sec": [round(rate, 1) for rate in rates],
    }


def bench_update_pair(pairs: int = 2_000_000) -> dict[str, Any]:
    acc = CorrelationAccumulator(n_variables=2)
    rng = random.Random(99)
    xs = [rng.gauss(0, 1) for _ in range(min(pairs, 200_000))]
    ys = [rng.gauss(0, 1) for _ in range(min(pairs, 200_000))]
    repeats = pairs // len(xs)
    started = time.perf_counter()
    for _ in range(repeats):
        for x, y in zip(xs, ys):
            acc.update_pair(0, 1, x, y)
    elapsed = time.perf_counter() - started
    return {
        "pair_updates": pairs,
        "median_pair_updates_per_sec": round(pairs / elapsed, 1),
        "elapsed_seconds": round(elapsed, 4),
    }


def memory_sweep(sizes: Sequence[int] = (8, 16, 32, 64, 128, 256)) -> list[dict[str, Any]]:
    sweep: list[dict[str, Any]] = []
    for v in sizes:
        acc = CorrelationAccumulator(n_variables=v)
        acc.update_batch(make_rows(v, 512, seed=7, missing_fraction=0.2))
        records = acc.state_record_count()
        sweep.append({
            "variables": v,
            "pair_records": records,
            "record_ratio_to_v_squared": round(records / (v * v), 6),
            "compact_state_bytes": acc.state_bytes_compact(),
            "compact_bytes_per_v_squared": round(acc.state_bytes_compact() / (v * v), 3),
            "native_struct_bytes": acc.state_bytes_native(),
        })
    return sweep


def build_report() -> dict[str, Any]:
    grid = []
    for v in (4, 8, 16, 32):
        grid.append(bench_update_loop(v, 100_000, rounds=3, missing_fraction=0.0))
    gate_config = bench_update_loop(8, 200_000, rounds=5, missing_fraction=0.0)
    missing_config = bench_update_loop(8, 100_000, rounds=3, missing_fraction=0.3)
    batch_v16 = bench_batch(16, 200_000, rounds=3, missing_fraction=0.1)
    pair_bench = bench_update_pair()
    memory = memory_sweep()
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = {
        "tool": "paircorr.benchmark",
        "version": __version__,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": __import__("os").cpu_count(),
        "backend": backend_name(),
        "gates": {
            "update_throughput_min_per_sec": THROUGHPUT_GATE_UPDATES_PER_SEC,
            "memory_record_ratio_max": MEMORY_RECORD_RATIO_GATE,
        },
        "headline_update_loop_v8_dense": gate_config,
        "update_loop_missing30_v8": missing_config,
        "throughput_grid": grid,
        "batch_v16": batch_v16,
        "update_pair_primitive": pair_bench,
        "memory_sweep": memory,
        "process_peak_rss_kb": rss_kb,
    }
    report["gate_results"] = evaluate_gates(report)
    return report


def evaluate_gates(report: dict[str, Any]) -> list[dict[str, Any]]:
    gates: list[dict[str, Any]] = []
    headline = report["headline_update_loop_v8_dense"]
    throughput = float(headline["median_updates_per_sec"])
    gates.append({
        "name": "update_throughput_>=_200000_per_sec",
        "passed": throughput >= THROUGHPUT_GATE_UPDATES_PER_SEC,
        "measured_median_per_sec": throughput,
        "threshold_per_sec": THROUGHPUT_GATE_UPDATES_PER_SEC,
        "margin": round(throughput / THROUGHPUT_GATE_UPDATES_PER_SEC, 2),
    })
    memory_ok = all(
        item["record_ratio_to_v_squared"] <= MEMORY_RECORD_RATIO_GATE
        for item in report["memory_sweep"]
    )
    gates.append({
        "name": "state_records_<=_1.2*V^2",
        "passed": memory_ok,
        "max_record_ratio": max(
            item["record_ratio_to_v_squared"] for item in report["memory_sweep"]
        ),
        "threshold": MEMORY_RECORD_RATIO_GATE,
    })
    # Quadratic scaling: doubling V roughly quadruples compact state bytes.
    sweep = report["memory_sweep"]
    ratios = []
    for a, b in zip(sweep, sweep[1:]):
        if b["variables"] == 2 * a["variables"]:
            ratios.append(b["compact_state_bytes"] / max(1, a["compact_state_bytes"]))
    scaling_ok = bool(ratios) and all(3.4 <= r <= 4.6 for r in ratios)
    gates.append({
        "name": "state_scales_O(V^2)",
        "passed": scaling_ok,
        "doubling_ratios": [round(r, 3) for r in ratios],
    })
    return gates


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="paircorr benchmarks")
    parser.add_argument("--check", action="store_true", help="exit non-zero if gates fail")
    parser.add_argument(
        "--output", default=str(ARTIFACTS / "benchmark_report.json"),
        help="report JSON path",
    )
    args = parser.parse_args(argv)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    report = build_report()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "headline_v8_dense_median_per_sec": report["headline_update_loop_v8_dense"]["median_updates_per_sec"],
        "missing30_v8_median_per_sec": report["update_loop_missing30_v8"]["median_updates_per_sec"],
        "batch_v16_median_per_sec": report["batch_v16"]["median_batch_rows_per_sec"],
        "pair_primitive_per_sec": report["update_pair_primitive"]["median_pair_updates_per_sec"],
        "memory_max_record_ratio": max(
            item["record_ratio_to_v_squared"] for item in report["memory_sweep"]
        ),
        "gates": report["gate_results"],
        "report": str(out_path),
    }, indent=2, ensure_ascii=False))
    if args.check and not all(g["passed"] for g in report["gate_results"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
