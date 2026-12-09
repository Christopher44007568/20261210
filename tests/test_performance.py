"""Throughput and memory-scaling requirements."""

import random
import time

from cluster_compare import compare, contingency_table, has_numpy

MIN_POINTS_PER_SECOND = 2_000_000


def _make_labels(n, k, seed):
    rng = random.Random(seed)
    return [rng.randrange(k) for _ in range(n)]


def test_throughput_at_least_two_million_points_per_second():
    n = 2_000_000
    a = _make_labels(n, 128, seed=1)
    b = _make_labels(n, 96, seed=2)
    start = time.perf_counter()
    result = compare(a, b)
    elapsed = time.perf_counter() - start
    rate = n / elapsed
    assert result.n_samples == n
    assert rate >= MIN_POINTS_PER_SECOND, (
        f"too slow: {rate:,.0f} points/s (numpy backend: {has_numpy()})"
    )


def test_memory_scales_with_nonempty_combinations_not_cluster_product():
    # 500 clusters per side, but the partitions are identical: only 500
    # non-empty combinations may be stored, not 500 * 500.
    n = 50_000
    k = 500
    a = _make_labels(n, k, seed=3)
    table = contingency_table(a, list(a))
    assert len(table.cells) <= k
    assert table.n_rows <= k
    assert table.n_cols <= k
    # A fully crossed table has k*k cells; the sparse structure must not.
    crossed = contingency_table(
        [i % k for i in range(k * k)],
        [(i // k) % k for i in range(k * k)],
    )
    assert len(crossed.cells) == k * k  # sanity: crossing really is dense
    assert len(table.cells) < len(crossed.cells) // 100
