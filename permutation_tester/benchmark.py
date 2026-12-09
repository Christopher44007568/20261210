"""Standard-library benchmarks and machine-readable performance gates."""

from __future__ import annotations

import json
import random
import resource
import statistics
import time
from pathlib import Path
from typing import Any

from .engine import permutation_test
from .quantile import quantile

QUANTILE_GATE_MS = 300.0


def quantile_benchmark(n: int = 1_000_000, repeats: int = 3) -> dict[str, Any]:
    rng = random.Random(950158)
    values = [rng.random() for _ in range(n)]
    timings_ms: list[float] = []
    result_value = 0.0
    for _ in range(repeats):
        started = time.perf_counter()
        result_value = quantile(values, 0.95, method="linear")
        timings_ms.append((time.perf_counter() - started) * 1000.0)
    median_ms = statistics.median(timings_ms)
    return {
        "name": "quantile_0.95_linear",
        "n": n,
        "repeats": repeats,
        "timings_ms": [round(value, 3) for value in timings_ms],
        "median_ms": round(median_ms, 3),
        "min_ms": round(min(timings_ms), 3),
        "max_ms": round(max(timings_ms), 3),
        "quantile_value": result_value,
        "gate_ms": QUANTILE_GATE_MS,
        "passed": median_ms < QUANTILE_GATE_MS,
    }


def permutation_benchmark(
    n_per_group: int = 200,
    n_permutations: int = 2_000,
    workers: int = 1,
    repeats: int = 3,
) -> dict[str, Any]:
    rng = random.Random(20261210)
    control = [rng.gauss(0.0, 1.0) for _ in range(n_per_group)]
    treatment = [rng.gauss(0.8, 1.0) for _ in range(n_per_group)]
    timings: list[float] = []
    fingerprints: list[str] = []
    for _ in range(repeats):
        started = time.perf_counter()
        result = permutation_test(
            [control, treatment],
            alternative="greater",
            n_permutations=n_permutations,
            seed=20261210,
            workers=workers,
            ci_method="none",
        )
        timings.append(result.elapsed_seconds)
        fingerprints.append(result.fingerprint())
    return {
        "name": "mean_difference_permutation_run",
        "n_per_group": n_per_group,
        "n_samples_total": 2 * n_per_group,
        "n_permutations": n_permutations,
        "workers": workers,
        "repeats": repeats,
        "elapsed_seconds": [round(value, 6) for value in timings],
        "median_seconds": round(statistics.median(timings), 6),
        "fingerprints_identical": len(set(fingerprints)) == 1,
        "fingerprint": fingerprints[0],
        "p_value": result.p_value,
    }


def memory_report(n_samples: int = 4_096, n_permutations: int = 512) -> dict[str, Any]:
    rng = random.Random(77158)
    group_a = [rng.random() for _ in range(n_samples // 2)]
    group_b = [rng.random() for _ in range(n_samples - n_samples // 2)]
    result = permutation_test(
        [group_a, group_b],
        n_permutations=n_permutations,
        seed=50158,
        workers=1,
        ci_method="none",
    )
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    budget = dict(result.state_budget)
    budget["process_max_rss_kb"] = rss_kb
    budget["single_worker_index_buffer_ratio"] = 1.0
    budget["passed_slot_budget"] = budget["index_buffer_slots_ratio_to_samples"] <= 1.3
    return {"n_samples": n_samples, "n_permutations": n_permutations, "budget": budget}


def run_suite() -> dict[str, Any]:
    report = {
        "tool": "permutation_tester.benchmark",
        "python": __import__("sys").version.split()[0],
        "quantile": quantile_benchmark(),
        "permutation_single_worker": permutation_benchmark(workers=1),
        "permutation_two_workers": permutation_benchmark(workers=2, repeats=2),
        "memory": memory_report(),
    }
    report["all_gates_passed"] = bool(
        report["quantile"]["passed"]
        and report["permutation_single_worker"]["fingerprints_identical"]
        and report["permutation_two_workers"]["fingerprints_identical"]
        and report["memory"]["budget"]["passed_slot_budget"]
    )
    return report


def write_report(path: str | Path = "artifacts/benchmark_report.json") -> dict[str, Any]:
    report = run_suite()
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run permutation tester benchmarks and gates")
    parser.add_argument("--check", action="store_true", help="exit non-zero if a gate fails")
    parser.add_argument("--output", default="artifacts/benchmark_report.json")
    args = parser.parse_args(argv)
    report = write_report(args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.check and not report["all_gates_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
