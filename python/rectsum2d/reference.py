"""Arbitrary-precision Python reference for 2D rectangle sums.

This implementation is intentionally simple and is used by the Python tests as
the high-precision oracle.  The native component uses signed 64-bit cells and
exact i128 corner arithmetic; the Python oracle uses arbitrary Python ints.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Iterable


def canonical_rect(rect: Sequence[int]) -> tuple[int, int, int, int]:
    y0, x0, y1, x1 = (int(value) for value in rect)
    if y0 > y1:
        y0, y1 = y1, y0
    if x0 > x1:
        x0, x1 = x1, x0
    return y0, x0, y1, x1


def rectangle_sum(matrix: Sequence[Sequence[int]], rect: Sequence[int]) -> int:
    """Return the exact sum over half-open ``[y0, y1) x [x0, x1)``."""
    y0, x0, y1, x1 = canonical_rect(rect)
    if y0 < 0 or x0 < 0 or y1 > len(matrix):
        raise IndexError("rectangle y boundary is outside the matrix")
    width = len(matrix[0]) if matrix else 0
    if x1 > width:
        raise IndexError("rectangle x boundary is outside the matrix")
    total = 0
    for row in matrix[y0:y1]:
        for value in row[x0:x1]:
            total += int(value)
    return total


def batch_rectangle_sum(
    matrix: Sequence[Sequence[int]], rects: Iterable[Sequence[int]]
) -> list[int]:
    return [rectangle_sum(matrix, rect) for rect in rects]
