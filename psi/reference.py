"""Independent whole-batch reference oracle.

This module is intentionally written as a separate, brute-force implementation
of the specification:

* quantile/width cuts are recomputed from the complete reference column using
  explicit sorting and interpolation;
* bin ownership is decided by a linear scan of the cut predicate
  ``sum(1 for c in cuts if c <= x)`` instead of :func:`bisect`;
* PSI is evaluated with :class:`decimal.Decimal` high-precision logarithms so
  the streaming component can be checked against a numerically independent
  target.

The production code and this oracle share the *documented convention* but not
the hot-path implementation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal, getcontext
from typing import Any, Sequence

from .bins import STRATEGY_QUANTILE, STRATEGY_WIDTH, _finite_float
from .model import ZERO_EPSILON, ZERO_SMOOTH, ZERO_STRICT

getcontext().prec = 50

_D = Decimal


def _oracle_interpolate(x0: float, x1: float, t: float) -> float:
    """Independent copy of the production overflow-safe interpolation."""
    result = x0 + (x1 - x0) * t
    if math.isfinite(result):
        return result
    return x0 * (1.0 - t) + x1 * t


def oracle_quantile_cuts(values: Sequence[Any], n_bins: int) -> tuple[float, ...]:
    """Recompute type-7 quantile cuts with independently written arithmetic."""
    # Quantiles are defined over finite observations; NaN/inf are excluded
    # from edge fitting and remain explicit invalid/tail states elsewhere.
    ordered = sorted(
        v for v in (_finite_float(x) for x in values) if v == v and math.isfinite(v)
    )
    n = len(ordered)
    if n == 0:
        raise ValueError("empty reference for oracle quantile")
    cuts: list[float] = []
    for j in range(1, n_bins):
        position = (n - 1) * (j / n_bins)
        left = int(position // 1)
        weight = position - left
        if left + 1 >= n:
            cuts.append(ordered[-1])
        else:
            # Same documented type-7 operation order as the production builder
            # so edge values are bit-identical; ownership is still checked by
            # the independent linear-scan predicate.
            cuts.append(_oracle_interpolate(ordered[left], ordered[left + 1], weight))
    return tuple(cuts)


def oracle_width_cuts(values: Sequence[Any], n_bins: int) -> tuple[float, ...]:
    ordered = [v for v in (_finite_float(x) for x in values) if math.isfinite(v)]
    low, high = min(ordered), max(ordered)
    if high == low:
        return (low,) * (n_bins - 1)
    return tuple(_oracle_interpolate(low, high, j / n_bins) for j in range(1, n_bins))


def brute_force_bin_index(cuts: Sequence[float], value: Any) -> int:
    """Bin index via the defining predicate, O(K) per value."""
    if value is None:
        raise ValueError("None is invalid")
    if isinstance(value, float) and value != value:
        raise ValueError("NaN is invalid")
    index = 0
    for cut in cuts:
        if cut <= value:
            index += 1
        else:
            break
    return index


def brute_force_counts(values: Sequence[Any], cuts: Sequence[float], n_bins: int) -> tuple[list[int], int]:
    counts = [0] * n_bins
    invalid = 0
    for value in values:
        if value is None or (isinstance(value, float) and value != value):
            invalid += 1
            continue
        counts[brute_force_bin_index(cuts, value)] += 1
    return counts, invalid


def decimal_psi(
    base_counts: Sequence[int],
    current_counts: Sequence[int],
    *,
    policy: str = ZERO_EPSILON,
    epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
) -> tuple[float, bool, list[float]]:
    """High-precision PSI for a count vector; returns ``(psi_float, finite, terms_float)``."""
    k = len(base_counts)
    nb = sum(base_counts)
    nc = sum(current_counts)
    terms_dec: list[Decimal] = []
    finite = True
    eps = _D(repr(float(epsilon)))
    alpha = _D(repr(float(smooth_alpha)))

    if policy == ZERO_SMOOTH:
        b_den = _D(nb) + alpha * k
        c_den = _D(nc) + alpha * k
        for i in range(k):
            p = (_D(base_counts[i]) + alpha) / b_den
            q = (_D(current_counts[i]) + alpha) / c_den
            terms_dec.append((q - p) * (q / p).ln())
    else:
        pb = [(_D(c) / _D(nb)) if nb else _D(0) for c in base_counts]
        qc = [(_D(c) / _D(nc)) if nc else _D(0) for c in current_counts]
        for i in range(k):
            p, q = pb[i], qc[i]
            if policy == ZERO_STRICT and ((p == 0 and q > 0) or (q == 0 and p > 0)):
                terms_dec.append(_D("Infinity"))
                finite = False
                continue
            if p == 0 and q == 0:
                terms_dec.append(_D(0))
            elif policy == ZERO_STRICT:
                terms_dec.append((q - p) * (q / p).ln())
            else:
                pl = p if p > eps else eps
                ql = q if q > eps else eps
                terms_dec.append((q - p) * (ql / pl).ln())

    if not finite:
        return float("inf"), False, [float("inf") if t == _D("Infinity") else float(t) for t in terms_dec]
    total = sum(terms_dec, _D(0))
    terms_float = [float(t) for t in terms_dec]
    return float(total), True, terms_float


@dataclass
class ReferenceFeature:
    name: str
    cuts: tuple[float, ...]
    n_bins: int
    base_counts: list[int]
    current_counts: list[int]
    base_invalid: int
    current_invalid: int
    psi: float
    finite: bool
    terms: list[float] = field(default_factory=list)


def whole_batch_feature(
    name: str,
    base_values: Sequence[Any],
    current_values: Sequence[Any],
    *,
    n_bins: int = 10,
    strategy: str = STRATEGY_QUANTILE,
    cuts: Sequence[float] | None = None,
    zero_policy: str = ZERO_EPSILON,
    epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
) -> ReferenceFeature:
    """Compute the reference answer for one feature from complete columns."""
    if cuts is not None:
        ref_cuts = tuple(float(c) for c in cuts)
    elif strategy == STRATEGY_QUANTILE:
        ref_cuts = oracle_quantile_cuts(base_values, n_bins)
    elif strategy == STRATEGY_WIDTH:
        ref_cuts = oracle_width_cuts(base_values, n_bins)
    else:
        raise ValueError(f"unknown strategy {strategy!r}")

    base_counts, base_invalid = brute_force_counts(base_values, ref_cuts, n_bins)
    current_counts, current_invalid = brute_force_counts(current_values, ref_cuts, n_bins)
    psi, finite, terms = decimal_psi(
        base_counts,
        current_counts,
        policy=zero_policy,
        epsilon=epsilon,
        smooth_alpha=smooth_alpha,
    )
    return ReferenceFeature(
        name=name,
        cuts=ref_cuts,
        n_bins=n_bins,
        base_counts=base_counts,
        current_counts=current_counts,
        base_invalid=base_invalid,
        current_invalid=current_invalid,
        psi=psi,
        finite=finite,
        terms=terms,
    )


def whole_batch_report(
    columns: dict[str, tuple[Sequence[Any], Sequence[Any]]],
    *,
    n_bins: int = 10,
    strategy: str = STRATEGY_QUANTILE,
    schemes: dict[str, Sequence[float]] | None = None,
    zero_policy: str = ZERO_EPSILON,
    epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
) -> dict[str, ReferenceFeature]:
    """Reference answer for many features: ``{name: (base_col, cur_col)}``."""
    schemes = schemes or {}
    return {
        name: whole_batch_feature(
            name,
            base,
            current,
            n_bins=n_bins,
            strategy=strategy,
            cuts=schemes.get(name),
            zero_policy=zero_policy,
            epsilon=epsilon,
            smooth_alpha=smooth_alpha,
        )
        for name, (base, current) in columns.items()
    }
