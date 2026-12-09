#!/usr/bin/env python3
"""Benchmark Elias-Fano membership against ordinary array binary search."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from array import array
from bisect import bisect_left
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elias_fano import EliasFano


SEED = 20261210


def make_workload(size: int, query_count: int, seed: int = SEED):
    import random

    rng = random.Random(seed)
    values = sorted(rng.randrange(1 << 32) for _ in range(size))
    queries = []
    for index in range(query_count):
        if index % 2 == 0:
            queries.append(values[rng.randrange(size)])
        else:
            queries.append(rng.randrange(1 << 32))
    return values, queries


def list_binary_contains(values: list[int], query: int) -> bool:
    low = 0
    high = len(values)
    while low < high:
        middle = (low + high) >> 1
        if values[middle] < query:
            low = middle + 1
        else:
            high = middle
    return low < len(values) and values[low] == query


def array_binary_contains(values: array[int], query: int) -> bool:
    low = 0
    high = len(values)
    while low < high:
        middle = (low + high) >> 1
        if values[middle] < query:
            low = middle + 1
        else:
            high = middle
    return low < len(values) and values[low] == query


def bisect_list_contains(values: list[int], query: int) -> bool:
    index = bisect_left(values, query)
    return index < len(values) and values[index] == query


def bisect_array_contains(values: array[int], query: int) -> bool:
    index = bisect_left(values, query)
    return index < len(values) and values[index] == query


def time_round(function, queries: list[int]) -> tuple[float, int]:
    checksum = 0
    start = time.perf_counter()
    for query in queries:
        checksum += 1 if function(query) else 0
    elapsed = time.perf_counter() - start
    return elapsed, checksum


def benchmark(function, queries: list[int], repeats: int, warmup: int = 2) -> dict:
    for _ in range(warmup):
        time_round(function, queries)
    times = []
    checksums = []
    for _ in range(repeats):
        elapsed, checksum = time_round(function, queries)
        times.append(elapsed)
        checksums.append(checksum)
    median_time = statistics.median(times)
    best_time = min(times)
    return {
        "median_s": median_time,
        "best_s": best_time,
        "median_queries_per_s": len(queries) / median_time,
        "best_queries_per_s": len(queries) / best_time,
        "median_ns_per_query": median_time / len(queries) * 1e9,
        "best_ns_per_query": best_time / len(queries) * 1e9,
        "checksums": checksums,
    }


def backend_name(table: EliasFano) -> str:
    if table._query_kernel is not None:
        return f"{type(table._query_kernel).__module__}.{type(table._query_kernel).__name__}"
    if table._ctypes_kernel is not None:
        return "elias_fano.native.NativeKernel"
    return "elias_fano.core.EliasFano._contains_python"


def run_benchmark(size: int = 2_000_000, query_count: int = 160_000, repeats: int = 7) -> dict:
    build_started = time.perf_counter()
    values, queries = make_workload(size, query_count)
    workload_seconds = time.perf_counter() - build_started

    ef_started = time.perf_counter()
    table = EliasFano.build(values)
    build_seconds = time.perf_counter() - ef_started

    raw_array = array("Q", values)

    ef_result = benchmark(table.contains, queries, repeats)
    list_result = benchmark(lambda query: list_binary_contains(values, query), queries, repeats)
    array_result = benchmark(
        lambda query: array_binary_contains(raw_array, query), queries, repeats
    )
    bisect_list_result = benchmark(
        lambda query: bisect_list_contains(values, query), queries, repeats
    )
    bisect_array_result = benchmark(
        lambda query: bisect_array_contains(raw_array, query), queries, repeats
    )

    encoded_size = table.encoded_size
    raw_size = size * 8
    compression_ratio = encoded_size / raw_size
    workset_size = table.rank_directory_size
    workset_ratio = workset_size / encoded_size

    speedup_list_median = list_result["median_s"] / ef_result["median_s"]
    speedup_list_best = list_result["best_s"] / ef_result["best_s"]
    speedup_array_median = array_result["median_s"] / ef_result["median_s"]
    speedup_bisect_list_median = bisect_list_result["median_s"] / ef_result["median_s"]

    checksums = {
        "elias_fano": ef_result["checksums"],
        "python_list_binary": list_result["checksums"],
        "raw_array_binary": array_result["checksums"],
        "bisect_list": bisect_list_result["checksums"],
        "bisect_array": bisect_array_result["checksums"],
    }
    correctness_ok = len({tuple(rounds) for rounds in checksums.values()}) == 1

    gates = {
        "correctness_checksums_match": correctness_ok,
        "compression_ratio_at_most_0_50": compression_ratio <= 0.50,
        "extra_workset_ratio_at_most_0_20": workset_ratio <= 0.20,
        "python_list_binary_speedup_median_at_least_5x": speedup_list_median >= 5.0,
    }

    report = {
        "seed": SEED,
        "size": size,
        "query_count": query_count,
        "repeats": repeats,
        "backend": backend_name(table),
        "workload_generation_seconds": workload_seconds,
        "build_seconds": build_seconds,
        "encoding": {
            "low_bits": table.low_bits,
            "rank_stride": table._rank_stride,
            "encoded_bytes": encoded_size,
            "raw_u64_list_bytes": raw_size,
            "compression_ratio": compression_ratio,
            "rank_workset_bytes": workset_size,
            "rank_workset_ratio_to_encoded": workset_ratio,
        },
        "throughput": {
            "elias_fano": ef_result,
            "python_list_binary": list_result,
            "raw_u64_array_binary": array_result,
            "bisect_python_list": bisect_list_result,
            "bisect_raw_u64_array": bisect_array_result,
        },
        "speedups": {
            "ef_vs_python_list_binary_median": speedup_list_median,
            "ef_vs_python_list_binary_best": speedup_list_best,
            "ef_vs_raw_u64_array_binary_median": speedup_array_median,
            "ef_vs_bisect_python_list_median": speedup_bisect_list_median,
        },
        "gates": gates,
        "passed": all(gates.values()),
    }
    return report


def print_report(report: dict) -> None:
    encoding = report["encoding"]
    speedups = report["speedups"]
    throughput = report["throughput"]
    print("Elias-Fano benchmark")
    print(f"  size={report['size']} queries={report['query_count']} repeats={report['repeats']}")
    print(f"  backend={report['backend']}")
    print(
        f"  encoding={encoding['encoded_bytes']} B "
        f"raw={encoding['raw_u64_list_bytes']} B "
        f"ratio={encoding['compression_ratio']:.4f} "
        f"rank_workset={encoding['rank_workset_ratio_to_encoded']:.4f}"
    )
    for name, result in throughput.items():
        print(
            f"  {name:28s} median={result['median_queries_per_s']:12.0f} q/s "
            f"({result['median_ns_per_query']:8.2f} ns/query)"
        )
    print(
        f"  speedup vs Python list binary: "
        f"median={speedups['ef_vs_python_list_binary_median']:.2f}x "
        f"best={speedups['ef_vs_python_list_binary_best']:.2f}x"
    )
    print(f"  speedup vs raw u64 array binary median: {speedups['ef_vs_raw_u64_array_binary_median']:.2f}x")
    print(f"  speedup vs bisect Python list median: {speedups['ef_vs_bisect_python_list_median']:.2f}x")
    for name, passed in report["gates"].items():
        print(f"  GATE {name}: {'PASS' if passed else 'FAIL'}")
    print("RESULT:", "PASS" if report["passed"] else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=2_000_000)
    parser.add_argument("--queries", type=int, default=160_000)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--json", type=str, default="")
    args = parser.parse_args()

    report = run_benchmark(args.size, args.queries, args.repeats)
    print_report(report)
    if args.json:
        output = Path(args.json)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"wrote {output}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
