"""Parity with the scikit-learn reference implementation (< 1e-10)."""

import random

import pytest

sklearn = pytest.importorskip("sklearn")

from sklearn.metrics import (  # noqa: E402
    adjusted_mutual_info_score,
    adjusted_rand_score,
)

from cluster_compare import (  # noqa: E402
    adjusted_mutual_information,
    adjusted_rand_index,
)

TOL = 1e-10


def _random_labels(rng, n, k, alphabet="int"):
    if alphabet == "int":
        return [rng.randrange(k) for _ in range(n)]
    return [f"cluster-{rng.randrange(k)}" for _ in range(n)]


@pytest.mark.parametrize("seed", range(25))
def test_random_partitions_match_sklearn(seed):
    rng = random.Random(seed)
    n = rng.choice([2, 3, 5, 17, 100, 1000, 5000])
    k_a = rng.choice([1, 2, 3, 7, 50])
    k_b = rng.choice([1, 2, 3, 7, 50])
    a = _random_labels(rng, n, k_a, "str" if seed % 2 else "int")
    b = _random_labels(rng, n, k_b, "int")
    ref_ari = adjusted_rand_score(a, b)
    ref_ami = adjusted_mutual_info_score(a, b)
    assert abs(adjusted_rand_index(a, b) - ref_ari) < TOL
    assert abs(adjusted_mutual_information(a, b) - ref_ami) < TOL
    # Symmetry.
    assert abs(adjusted_rand_index(b, a) - ref_ari) < TOL
    assert abs(adjusted_mutual_information(b, a) - ref_ami) < TOL


@pytest.mark.parametrize(
    "a,b",
    [
        ([], []),
        ([0], [0]),
        ([0, 0, 0, 0], [0, 0, 0, 0]),
        ([0, 0, 1, 1], [1, 1, 0, 0]),
        ([0, 1, 2, 3], [0, 0, 0, 0]),
        ([0, 0, 1, 2], [0, 0, 1, 1]),
        ([0, 0, 1, 1], [0, 1, 0, 1]),
        (list(range(200)), [0] * 200),
        ([i % 2 for i in range(101)], [i % 3 for i in range(101)]),
    ],
)
def test_degenerate_partitions_match_sklearn(a, b):
    assert abs(adjusted_rand_index(a, b) - adjusted_rand_score(a, b)) < TOL
    assert (
        abs(adjusted_mutual_information(a, b) - adjusted_mutual_info_score(a, b))
        < TOL
    )


def test_permuted_label_names_match_sklearn():
    rng = random.Random(7)
    a = _random_labels(rng, 2000, 9, "str")
    b = _random_labels(rng, 2000, 9, "str")
    perm = {}
    shuffled = list(set(b))
    rng.shuffle(shuffled)
    for new, old in zip(shuffled, set(b)):
        perm[old] = new
    b_perm = [perm[x] for x in b]
    assert abs(adjusted_rand_index(a, b) - adjusted_rand_index(a, b_perm)) == 0.0
    assert abs(adjusted_mutual_information(a, b) - adjusted_mutual_information(a, b_perm)) == 0.0
    assert abs(adjusted_rand_index(a, b_perm) - adjusted_rand_score(a, b_perm)) < TOL
    assert (
        abs(adjusted_mutual_information(a, b_perm) - adjusted_mutual_info_score(a, b_perm))
        < TOL
    )


def test_expected_mutual_information_matches_sklearn():
    from sklearn.metrics.cluster import (
        contingency_matrix,
        expected_mutual_information,
    )

    from cluster_compare._metrics import _expected_mutual_information

    rng = random.Random(11)
    for _ in range(40):
        n = rng.choice([2, 3, 10, 100, 5000, 100000])
        k_a = rng.choice([1, 2, 5, 30])
        k_b = rng.choice([1, 2, 5, 30])
        a = _random_labels(rng, n, k_a)
        b = _random_labels(rng, n, k_b)
        cm = contingency_matrix(a, b)
        ref = expected_mutual_information(cm, n)
        rows = [int(x) for x in cm.sum(axis=1)]
        cols = [int(x) for x in cm.sum(axis=0)]
        assert abs(_expected_mutual_information(rows, cols, n) - ref) < TOL


def test_large_scale_parity():
    rng = random.Random(123)
    for n, k_a, k_b in [(200_000, 500, 700), (50_000, 2000, 2000), (100_000, 2, 2)]:
        a = [(x * x) % k_a for x in _random_labels(rng, n, k_a)]
        b = _random_labels(rng, n, k_b)
        assert abs(adjusted_rand_index(a, b) - adjusted_rand_score(a, b)) < TOL
        assert (
            abs(adjusted_mutual_information(a, b) - adjusted_mutual_info_score(a, b))
            < TOL
        )
