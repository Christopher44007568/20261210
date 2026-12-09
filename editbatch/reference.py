"""Independent pure-Python reference implementations (the oracle).

These are deliberately simple, textbook dynamic programs used by the test
suite and the benchmark's naive baseline. They share no code with the C++
engine, so byte-for-byte (value-for-value) agreement is a real parity check.
"""

from __future__ import annotations

from collections.abc import Sequence


def levenshtein_naive(a: bytes, b: bytes) -> int:
    """Full-matrix unit-cost Levenshtein distance."""
    n, m = len(a), len(b)
    previous = list(range(m + 1))
    for i in range(1, n + 1):
        current = [i] + [0] * m
        ai = a[i - 1]
        for j in range(1, m + 1):
            substitution = previous[j - 1] + (0 if ai == b[j - 1] else 1)
            deletion = previous[j] + 1
            insertion = current[j - 1] + 1
            current[j] = min(substitution, deletion, insertion)
        previous = current
    return previous[m]


def prefix_end_naive(a: bytes, b: bytes) -> tuple[int, int]:
    """Reference for the primary ``batch_score`` semantics.

    Returns ``(min_k Lev(a, b[:k]), earliest minimizing k)`` with k in
    ``[0, len(b)]`` and a strict-less scan (earliest endpoint wins ties).
    """
    n, m = len(a), len(b)
    previous = list(range(m + 1))
    for i in range(1, n + 1):
        current = [i] + [0] * m
        ai = a[i - 1]
        for j in range(1, m + 1):
            substitution = previous[j - 1] + (0 if ai == b[j - 1] else 1)
            deletion = previous[j] + 1
            insertion = current[j - 1] + 1
            current[j] = min(substitution, deletion, insertion)
        previous = current
    last_row = previous
    best_score = last_row[0]
    best_end = 0
    for k in range(1, m + 1):
        if last_row[k] < best_score:
            best_score = last_row[k]
            best_end = k
    return best_score, best_end


def substring_end_naive(a: bytes, b: bytes) -> tuple[int, int]:
    """Reference for approximate-substring alignment (free start in b).

    The first DP row is initialized to zero (the prefix of b before the
    match is free); the answer is the minimum of the final row with the
    earliest column winning ties.
    """
    n, m = len(a), len(b)
    previous = [0] * (m + 1)
    for i in range(1, n + 1):
        current = [i] + [0] * m
        ai = a[i - 1]
        for j in range(1, m + 1):
            substitution = previous[j - 1] + (0 if ai == b[j - 1] else 1)
            deletion = previous[j] + 1
            insertion = current[j - 1] + 1
            current[j] = min(substitution, deletion, insertion)
        previous = current
    last_row = previous
    best_score = last_row[0]
    best_end = 0
    for k in range(1, m + 1):
        if last_row[k] < best_score:
            best_score = last_row[k]
            best_end = k
    return best_score, best_end


def prefix_end_rolling_naive(a: bytes, b: bytes) -> tuple[int, int]:
    """Memory-light rolling variant of :func:`prefix_end_naive`.

    Same recurrence and tie rule as the C++ column sweep, written in plain
    Python; used for very long length-gap cases where a full matrix is
    wasteful.
    """
    n, m = len(a), len(b)
    column = list(range(n + 1))
    best_score = n
    best_end = 0
    for j in range(1, m + 1):
        diagonal = column[0]
        column[0] = j
        bj = b[j - 1]
        for i in range(1, n + 1):
            old = column[i]
            up = column[i - 1]
            current = min(
                diagonal + (0 if a[i - 1] == bj else 1),
                up + 1,
                old + 1,
            )
            diagonal = old
            column[i] = current
        if column[n] < best_score:
            best_score = column[n]
            best_end = j
    return best_score, best_end


def batch_prefix_end_naive(pairs: Sequence[tuple[bytes, bytes]]
                            ) -> list[tuple[int, int]]:
    return [prefix_end_naive(a, b) for a, b in pairs]
