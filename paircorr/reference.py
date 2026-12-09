"""Independent reference oracles used by the acceptance gates.

The Decimal oracle computes the exact Pearson correlation of the *binary64
input values* (``Decimal(float)`` preserves the exact float value) at 60
digits of precision, completely independently of the Welford kernels.
A ``math.fsum`` two-pass float oracle is provided for larger datasets.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, getcontext
from typing import Any, Optional, Sequence

from .core import (
    STATUS_INSUFFICIENT,
    STATUS_OK,
    STATUS_ZERO_VAR_BOTH,
    STATUS_ZERO_VAR_X,
    STATUS_ZERO_VAR_Y,
    MISSING_TOKENS,
)

getcontext().prec = 60


@dataclass(frozen=True)
class ReferencePair:
    n: int
    correlation: Optional[float]
    status: str
    decimal_r: Optional[Decimal] = None


def reference_cell(value: Any, missing_values: frozenset[float] = frozenset()) -> Optional[float]:
    """Canonical missing rule shared conceptually with the accumulator."""
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        f = float(value)
        if math.isnan(f) or not math.isfinite(f) or f in missing_values:
            return None
        return f
    if isinstance(value, str):
        token = value.strip().lower()
        if token in MISSING_TOKENS:
            return None
        f = float(token)
        if math.isnan(f) or not math.isfinite(f) or f in missing_values:
            return None
        return f
    raise TypeError(f"unsupported cell {value!r}")


def paired_values(
    rows: Sequence[Sequence[Any]],
    i: int,
    j: int,
    missing_values: Sequence[float] = (),
) -> list[tuple[float, float]]:
    sentinels = frozenset(float(v) for v in missing_values)
    pairs: list[tuple[float, float]] = []
    for row in rows:
        x = reference_cell(row[i], sentinels)
        y = reference_cell(row[j], sentinels)
        if x is not None and y is not None:
            pairs.append((x, y))
    return pairs


def decimal_pair_reference(
    rows: Sequence[Sequence[Any]],
    i: int,
    j: int,
    missing_values: Sequence[float] = (),
) -> ReferencePair:
    """High-precision ground truth for one pair."""
    pairs = paired_values(rows, i, j, missing_values)
    n = len(pairs)
    if n < 2:
        return ReferencePair(n, None, STATUS_INSUFFICIENT)
    dx = [Decimal(x) for x, _ in pairs]
    dy = [Decimal(y) for _, y in pairs]
    nd = Decimal(n)
    mx = sum(dx, Decimal(0)) / nd
    my = sum(dy, Decimal(0)) / nd
    sxx = sum(((x - mx) ** 2 for x in dx), Decimal(0))
    syy = sum(((y - my) ** 2 for y in dy), Decimal(0))
    sxy = sum(((x - mx) * (y - my) for x, y in zip(dx, dy)), Decimal(0))
    zx = sxx == 0
    zy = syy == 0
    if zx and zy:
        return ReferencePair(n, None, STATUS_ZERO_VAR_BOTH)
    if zx:
        return ReferencePair(n, None, STATUS_ZERO_VAR_X)
    if zy:
        return ReferencePair(n, None, STATUS_ZERO_VAR_Y)
    r_dec = sxy / (sxx.sqrt() * syy.sqrt())
    r = float(r_dec)
    if r > 1.0:
        r = 1.0
    elif r < -1.0:
        r = -1.0
    return ReferencePair(n, r, STATUS_OK, decimal_r=r_dec)


def fsum_pair_reference(
    rows: Sequence[Sequence[Any]],
    i: int,
    j: int,
    missing_values: Sequence[float] = (),
) -> ReferencePair:
    """Two-pass ``math.fsum`` float reference (independent summation order)."""
    pairs = paired_values(rows, i, j, missing_values)
    n = len(pairs)
    if n < 2:
        return ReferencePair(n, None, STATUS_INSUFFICIENT)
    mx = math.fsum(x for x, _ in pairs) / n
    my = math.fsum(y for _, y in pairs) / n
    cx = [x - mx for x, _ in pairs]
    cy = [y - my for _, y in pairs]
    sxx = math.fsum(v * v for v in cx)
    syy = math.fsum(v * v for v in cy)
    sxy = math.fsum(a * b for a, b in zip(cx, cy))
    if sxx <= 0.0 and syy <= 0.0:
        return ReferencePair(n, None, STATUS_ZERO_VAR_BOTH)
    if sxx <= 0.0:
        return ReferencePair(n, None, STATUS_ZERO_VAR_X)
    if syy <= 0.0:
        return ReferencePair(n, None, STATUS_ZERO_VAR_Y)
    r = sxy / math.sqrt(sxx * syy)
    return ReferencePair(n, max(-1.0, min(1.0, r)), STATUS_OK)


def relative_error(got: Optional[float], ref: Optional[float], floor: float = 1e-12) -> float:
    """Relative error with a small absolute floor for near-zero references."""
    if ref is None:
        return 0.0 if got is None else float("inf")
    if got is None:
        return float("inf")
    return abs(got - ref) / max(abs(ref), floor)
