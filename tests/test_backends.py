"""The pure-Python and numpy code paths must agree exactly/closely."""

import random

from cluster_compare._contingency import (
    _cells_pure,
    _cells_numpy,
    _factorize,
    has_numpy,
)
from cluster_compare._metrics import _emi_pair_numpy, _emi_pair_scalar


def _codes(labels):
    _, codes = _factorize(labels)
    return codes


def test_pure_and_numpy_cells_agree():
    rng = random.Random(5)
    a = [rng.randrange(37) for _ in range(20_000)]
    b = [f"c{rng.randrange(23)}" for _ in range(20_000)]
    pure = _cells_pure(a, b, _codes(a), _codes(b))
    if has_numpy():
        fast = _cells_numpy(a, b, _codes(a), _codes(b), 23)
        assert pure == fast


def test_scalar_and_numpy_emi_agree():
    rng = random.Random(6)
    from math import log

    for _ in range(30):
        n = rng.choice([10, 100, 5000, 100_000])
        row = rng.randrange(1, n)
        col = rng.randrange(1, n)
        log_n = log(n)
        log_rc = log(row * col)
        scalar = _emi_pair_scalar(row, col, n, log_n, log_rc)
        if has_numpy():
            fast = _emi_pair_numpy(row, col, n, log_n, log_rc)
            assert abs(scalar - fast) < 1e-12
        # Sanity: a single pair's contribution is bounded above by log(n).
        assert scalar <= log_n + 1e-9
