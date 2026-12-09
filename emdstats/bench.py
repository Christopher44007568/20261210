"""Merge-latency benchmark entry point for emdstats.

Runs repeated :meth:`Distribution.merge` calls on deterministic Gaussian
workloads and reports latency percentiles as JSON::

    python -m emdstats.bench --size 100000 --iters 300
    EMDSTATS_NO_NATIVE=1 python -m emdstats.bench --size 20000 --iters 300

The acceptance audit invokes this module in a subprocess to measure the
shipped backend and the pure-Python fallback independently.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from typing import Dict, List

from . import Distribution, engine_name


def percentile_linear(ordered: List[float], q: float) -> float:
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[int(position)]
    fraction = position - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def run_merge_bench(
    size_per_side: int,
    iterations: int = 300,
    warmup: int = 20,
    seed: int = 20261210,
) -> Dict[str, float]:
    rng = random.Random(seed)
    distribution_a = Distribution([rng.gauss(0.0, 10.0) for _ in range(size_per_side)])
    distribution_b = Distribution([rng.gauss(0.0, 10.0) for _ in range(size_per_side)])

    for _ in range(warmup):
        distribution_a.merge(distribution_b)

    timings_ms: List[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        distribution_a.merge(distribution_b)
        timings_ms.append((time.perf_counter() - started) * 1000.0)
    timings_ms.sort()

    nearest_index = math.ceil(0.99 * len(timings_ms)) - 1
    return {
        "size_per_side": size_per_side,
        "iterations": iterations,
        "warmup": warmup,
        "engine": engine_name(),
        "support_a": len(distribution_a),
        "support_b": len(distribution_b),
        "p50_ms": timings_ms[len(timings_ms) // 2],
        "p99_nearest_ms": timings_ms[nearest_index],
        "p99_linear_ms": percentile_linear(timings_ms, 0.99),
        "p95_ms": percentile_linear(timings_ms, 0.95),
        "max_ms": timings_ms[-1],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="emdstats merge latency benchmark")
    parser.add_argument("--size", type=int, default=100000, help="samples per side")
    parser.add_argument("--iters", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261210)
    args = parser.parse_args(argv)
    report = run_merge_bench(args.size, args.iters, args.warmup, args.seed)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
