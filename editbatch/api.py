"""Public Python API for the C++ batch edit-distance scoring component.

Primary result type :class:`ScoreResult` is a ``(score, end)`` pair:

* ``score`` is the exact unit-cost Levenshtein cost of the best alignment.
* ``end`` is the stable ending offset in the second input byte string.

The default :func:`batch_score` implements end-anchored prefix scoring: the
whole first string (the query) is aligned against a prefix of the second
string (the target), and the target suffix is free. The reported ``end`` is
the exclusive offset of that prefix (equal to the 1-based position of the
last consumed byte). Among endpoints with the same minimal score the earliest
one is returned, so results are deterministic for tied optimal paths.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

from . import _native

__all__ = [
    "ScoreResult",
    "EditBatchError",
    "batch_score",
    "score_pair",
    "batch_score_vectors",
    "batch_substring_score",
    "substring_score_pair",
    "batch_levenshtein",
    "levenshtein",
    "edit_distance",
    "batch_edit_distance",
    "native_version",
]


class ScoreResult(NamedTuple):
    """Stable per-pair result.

    ``score``: minimal edit cost (non-negative integer).
    ``end``: chosen ending offset in the target bytes (``0..len(target)``).
    """

    score: int
    end: int

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"ScoreResult(score={self.score}, end={self.end})"


def _coerce_pairs(pairs: Iterable[tuple[object, object]]
                  ) -> tuple[list[object], list[object]]:
    left: list[object] = []
    right: list[object] = []
    for pair in pairs:
        try:
            a, b = pair
        except (TypeError, ValueError) as exc:
            raise TypeError(
                "each batch item must be a (query, target) pair"
            ) from exc
        left.append(a)
        right.append(b)
    return left, right


def batch_score(pairs: Iterable[tuple[object, object]], *,
                threads: int = 1) -> list[ScoreResult]:
    """Score a batch of ``(query, target)`` pairs with prefix-end semantics.

    Accepts ``str`` (UTF-8 encoded), ``bytes``, ``bytearray``,
    ``memoryview`` or iterables of byte integers. Binary data with NUL or
    high bytes is handled verbatim. Inputs are never modified.
    """
    left, right = _coerce_pairs(pairs)
    raw = _native.batch_native(
        left, right, _native.MODE_PREFIX_END, threads=threads)
    return [ScoreResult(score=score, end=end) for score, end in raw]


def batch_score_vectors(queries: Sequence[object], targets: Sequence[object],
                        *, threads: int = 1) -> list[ScoreResult]:
    """Like :func:`batch_score` but takes two parallel sequences."""
    if len(queries) != len(targets):
        raise ValueError("queries and targets must have the same length")
    raw = _native.batch_native(
        list(queries), list(targets), _native.MODE_PREFIX_END,
        threads=threads)
    return [ScoreResult(score=score, end=end) for score, end in raw]


def score_pair(query: object, target: object) -> ScoreResult:
    """Score a single ``(query, target)`` pair with prefix-end semantics."""
    return batch_score([(query, target)])[0]


def batch_substring_score(pairs: Iterable[tuple[object, object]], *,
                         threads: int = 1) -> list[ScoreResult]:
    """Approximate-substring variant: the match may start anywhere in target.

    Both ends of the target are free; the returned ``end`` is the earliest
    minimizing column. This is the fuzzy-window counterpart of
    :func:`batch_score`.
    """
    left, right = _coerce_pairs(pairs)
    raw = _native.batch_native(
        left, right, _native.MODE_SUBSTRING_END, threads=threads)
    return [ScoreResult(score=score, end=end) for score, end in raw]


def substring_score_pair(query: object, target: object) -> ScoreResult:
    """Single-pair version of :func:`batch_substring_score`."""
    return batch_substring_score([(query, target)])[0]


def batch_levenshtein(pairs: Iterable[tuple[object, object]], *,
                      threads: int = 1) -> list[int]:
    """Plain unit-cost Levenshtein distance for a batch of pairs."""
    left, right = _coerce_pairs(pairs)
    raw = _native.batch_native(
        left, right, _native.MODE_FULL, threads=threads)
    return [score for score, _end in raw]


def levenshtein(a: object, b: object) -> int:
    """Plain unit-cost Levenshtein distance between two inputs."""
    return batch_levenshtein([(a, b)])[0]


# Convenience aliases matching common Python naming.
edit_distance = levenshtein
batch_edit_distance = batch_levenshtein
batch_score_end = batch_score
score_with_end = score_pair


def native_version() -> str:
    """Return the native engine version string."""
    return _native.native_version()


# Re-exported for callers that want the exception type without importing
# the private module.
EditBatchError = _native.EditBatchError
