"""Pure-Python arbitrary-precision 2D prefix backend.

The Rust/ctypes engine is the performance path and supports signed 64-bit
cells with exact i128 totals.  This small backend uses Python integers directly
and is intended for unusually large cell values or independent oracle-style
checks on small matrices.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .reference import canonical_rect


class ExactRectSum2D:
    """Arbitrary-precision half-open 2D prefix table."""

    def __init__(self, matrix: Sequence[Sequence[Any]]) -> None:
        self.rows = len(matrix)
        if self.rows == 0:
            raise ValueError("matrix must not be empty")
        self.cols = len(matrix[0])
        if any(len(row) != self.cols for row in matrix):
            raise ValueError("all matrix rows must have the same width")
        self.prefix = [[0] * (self.cols + 1) for _ in range(self.rows + 1)]
        for row_index, row in enumerate(matrix, start=1):
            row_cumulative = 0
            previous_prefix = self.prefix[row_index - 1]
            current_prefix = self.prefix[row_index]
            for col_index, value in enumerate(row, start=1):
                row_cumulative += int(value)
                current_prefix[col_index] = (
                    previous_prefix[col_index] + row_cumulative
                )

    def query_one(self, rect: Sequence[int]) -> int:
        return self.query([rect])[0]

    def query(self, rects: Sequence[Sequence[int]]) -> list[int]:
        results: list[int] = []
        for raw_rect in rects:
            y0, x0, y1, x1 = canonical_rect(raw_rect)
            if y0 < 0 or x0 < 0 or y1 > self.rows or x1 > self.cols:
                raise IndexError("rectangle boundary is outside the matrix")
            prefix = self.prefix
            results.append(
                prefix[y1][x1] - prefix[y0][x1] - prefix[y1][x0] + prefix[y0][x0]
            )
        return results

    def query_inclusive(self, rects: Sequence[Sequence[int]]) -> list[int]:
        if isinstance(rects, Sequence) and rects and isinstance(rects[0], int):
            raw_rects = [rects]
        else:
            raw_rects = list(rects)
        converted = []
        for rect in raw_rects:
            y0, x0, y1, x1 = canonical_rect(rect)
            converted.append((y0, x0, y1 + 1, x1 + 1))
        return self.query(converted)

    def close(self) -> None:
        self.prefix.clear()

    def __enter__(self) -> "ExactRectSum2D":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
