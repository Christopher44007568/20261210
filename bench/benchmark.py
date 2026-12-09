#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ksdiff import ks_diff  # noqa: E402


def make_float_sample(n: int, seed: int) -> list[float]:
    import random

    rng = random.Random(seed)
    return [rng.random() for _ in range(n)]


def time_call(fn, repeats: int, warmup: int = 1) -> list[float]:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    return samples


def run_benchmark(n_each: int, repeats: int) -> dict:
    a = make_float_sample(n_each, 20261210)
    b = make_float_sample(n_each, 20261211)

    # Ordinary full sort baseline: built-in sorted() over the same two input
    # lists.  sorted() does not mutate the generated samples.
    baseline_samples = time_call(
        lambda: (sorted(a), sorted(b)), repeats=repeats, warmup=1
    )

    # Full component path: missing-aware compact conversion, exact radix sort,
    # exact rational scan and canonical location selection.
    component_samples = time_call(
        lambda: ks_diff(a, b, backend="auto", p_value=False),
        repeats=repeats,
        warmup=1,
    )

    baseline_median = statistics.median(baseline_samples)
    component_median = statistics.median(component_samples)
    speedup = baseline_median / component_median

    parity_a = make_float_sample(min(200_000, n_each), 4242)
    parity_b = make_float_sample(min(200_000, n_each), 4243)
    native_result = ks_diff(parity_a, parity_b, backend="native", p_value=False)
    python_result = ks_diff(parity_a, parity_b, backend="python", p_value=False)
    parity_ok = (
        native_result.statistic == python_result.statistic
        and native_result.location == python_result.location
    )

    return {
        "tool": "ksdiff",
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "cpu_count": __import__("os").cpu_count(),
        },
        "workload": {
            "n_a": n_each,
            "n_b": n_each,
            "total_samples": 2 * n_each,
            "value_type": "float64",
            "repeats": repeats,
        },
        "baseline_ordinary_full_sort_seconds": {
            "samples": baseline_samples,
            "median": baseline_median,
            "min": min(baseline_samples),
        },
        "ksdiff_end_to_end_seconds": {
            "samples": component_samples,
            "median": component_median,
            "min": min(component_samples),
        },
        "speedup_median": speedup,
        "required_speedup": 4.0,
        "gate_passed": speedup >= 4.0 and parity_ok,
        "parity_native_vs_python": parity_ok,
        "parity_statistic": native_result.statistic,
        "parity_location": native_result.location,
        "backend": native_result.backend,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="ksdiff performance gate")
    parser.add_argument("--n-each", type=int, default=1_000_000)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--output", default=str(ROOT / "artifacts" / "benchmark-report.json"))
    args = parser.parse_args()

    report = run_benchmark(args.n_each, args.repeats)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    print(json.dumps({
        "n_each": args.n_each,
        "baseline_median_s": round(report["baseline_ordinary_full_sort_seconds"]["median"], 4),
        "component_median_s": round(report["ksdiff_end_to_end_seconds"]["median"], 4),
        "speedup_median": round(report["speedup_median"], 3),
        "parity": report["parity_native_vs_python"],
        "gate_passed": report["gate_passed"],
        "report": str(output_path),
    }, ensure_ascii=False, indent=2))

    if args.strict and not report["gate_passed"]:
        print("PERFORMANCE/PARITY GATE FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
