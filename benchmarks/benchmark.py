"""Throughput benchmark: compares both counting backends and reports
points-per-second against the 2,000,000 points/s requirement."""

import random
import sys
import time

sys.path.insert(0, ".")

import cluster_compare
from cluster_compare import compare


def make_labels(n, k, seed):
    rng = random.Random(seed)
    return [rng.randrange(k) for _ in range(n)]


def run(n=2_000_000, k_a=128, k_b=96):
    a = make_labels(n, k_a, seed=1)
    b = make_labels(n, k_b, seed=2)
    start = time.perf_counter()
    result = compare(a, b)
    elapsed = time.perf_counter() - start
    rate = n / elapsed
    backend = "numpy" if cluster_compare.has_numpy() else "pure-python"
    print(f"backend            : {backend}")
    print(f"samples            : {n:,}")
    print(f"non-empty cells    : {len(result.contingency.cells):,}")
    print(f"ARI                : {result.ari:.12f}")
    print(f"AMI                : {result.ami:.12f}")
    print(f"elapsed            : {elapsed:.3f} s")
    print(f"throughput         : {rate:,.0f} points/s")
    ok = rate >= 2_000_000
    print(f"requirement >= 2M/s: {'PASS' if ok else 'FAIL'}")
    return ok


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
