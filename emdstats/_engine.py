"""Pure-Python exact kernels for :mod:`emdstats`.

The core of the tool is a sorted, de-duplicated weighted support and the
one-dimensional cumulative-mass sweep that computes the Earth Mover's Distance
(Wasserstein-1 with L1 ground cost).  Everything here is deterministic and
order-independent at the mathematical level: coordinates are always sorted and
equal coordinates have their masses summed.

A optional C accelerator (see :mod:`emdstats._native`) may replace the hot
loops; this module remains the reference implementation and the fallback.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

__all__ = [
    "EMDStatus",
    "as_finite_float",
    "aggregate",
    "merge_sorted",
    "w1_sweep",
    "weighted_quantile",
    "mass_total",
]


class EMDStatus:
    OK = "ok"
    BOTH_EMPTY = "both_empty"
    ONE_EMPTY = "one_empty"


def as_finite_float(value: object, what: str = "value") -> float:
    """Convert a numeric observation to a finite binary64 float.

    Booleans are accepted as ``0``/``1``; strings are not accepted here (the
    IO layer parses text before calling the engine).  ``NaN``/``±Inf`` and
    non-numeric objects raise :class:`ValueError`.
    """
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{what} must be a real number, got {value!r}") from exc
    if not math.isfinite(result):
        raise ValueError(f"{what} must be finite, got {value!r}")
    return result


def mass_total(weights: Sequence[float]) -> float:
    """Correctly-rounded sum of masses (``math.fsum``)."""
    return math.fsum(weights)


def aggregate(
    values: Sequence[object],
    weights: Optional[Sequence[object]] = None,
) -> Tuple[list, list, dict]:
    """Aggregate raw observations into sorted unique support.

    Parameters
    ----------
    values:
        Observed coordinates.  Duplicates (including ``1`` and ``1.0``) are
        merged into one support point.
    weights:
        Optional per-observation masses.  ``None`` means every observation has
        mass ``1`` (plain empirical samples).  A weight equal to zero is a
        zero-mass point: it is counted in ``dropped_zero_mass`` and never
        becomes a support point, so it cannot inflate sample counts or shift
        quantiles.  Negative weights are rejected because an empirical
        distribution is a non-negative measure.

    Returns
    -------
    (xs, ws, info):
        ``xs`` strictly increasing finite floats, ``ws`` positive floats of
        the same length, and an info dict with ingestion counters.
    """
    if weights is not None:
        try:
            weight_count = len(weights)
        except TypeError as exc:
            raise ValueError("weights must be a sequence") from exc
        value_count = len(values)  # type: ignore[arg-type]
        if weight_count != value_count:
            raise ValueError(
                f"values and weights length mismatch: {value_count} != {weight_count}"
            )

    buckets: dict[float, float] = {}
    dropped_zero = 0
    ingested = 0

    if weights is None:
        for raw_value in values:
            x = as_finite_float(raw_value, "sample value")
            ingested += 1
            buckets[x] = buckets.get(x, 0.0) + 1.0
    else:
        for raw_value, raw_weight in zip(values, weights):  # type: ignore[arg-type]
            x = as_finite_float(raw_value, "sample value")
            w = as_finite_float(raw_weight, "weight")
            ingested += 1
            if w < 0.0:
                raise ValueError(
                    f"weights must be non-negative; got {raw_weight!r} at value {raw_value!r}"
                )
            if w == 0.0:
                dropped_zero += 1
                continue
            buckets[x] = buckets.get(x, 0.0) + w

    xs = sorted(buckets)
    ws = [buckets[x] for x in xs]
    info = {
        "ingested": ingested,
        "dropped_zero_mass": dropped_zero,
        "support_points": len(xs),
    }
    return xs, ws, info


def merge_sorted(
    xa: Sequence[float],
    wa: Sequence[float],
    xb: Sequence[float],
    wb: Sequence[float],
) -> Tuple[list, list]:
    """Linear merge of two sorted unique positive-mass supports.

    Equal coordinates are combined by adding their masses.  The operation is
    deterministic: given the same two inputs the output is identical, and
    merging shard summaries is commutative at the mathematical level.
    """
    na = len(xa)
    nb = len(xb)
    if na == 0:
        return list(xb), list(wb)
    if nb == 0:
        return list(xa), list(wa)

    ox: list[float] = []
    ow: list[float] = []
    append_x = ox.append
    append_w = ow.append
    i = 0
    j = 0

    while i < na and j < nb:
        a = xa[i]
        b = xb[j]
        if a < b:
            append_x(a)
            append_w(wa[i])
            i += 1
        elif a > b:
            append_x(b)
            append_w(wb[j])
            j += 1
        else:
            append_x(a)
            append_w(wa[i] + wb[j])
            i += 1
            j += 1

    if i < na:
        ox.extend(xa[i:])
        ow.extend(wa[i:])
    if j < nb:
        ox.extend(xb[j:])
        ow.extend(wb[j:])
    return ox, ow


def w1_sweep(
    xa: Sequence[float],
    wa: Sequence[float],
    xb: Sequence[float],
    wb: Sequence[float],
    normalize: bool = True,
) -> Tuple[float, str]:
    """Exact 1-D Wasserstein-1 / EMD via the CDF-difference sweep.

    The two inputs must be sorted unique supports with positive masses (as
    produced by :func:`aggregate` or :func:`merge_sorted`).

    With ``normalize=True`` (the default for *distributions*), each measure is
    scaled to total mass one, matching the standard empirical-distribution
    definition and ``scipy.stats.wasserstein_distance`` semantics.  With
    ``normalize=False`` the raw masses are used (transport cost in
    value x mass units; the sweep leaves any residual total-mass imbalance at
    the extreme endpoints, i.e. free disposal outside the observed span).

    Empty sides are supported: both empty returns ``(0.0, EMDStatus.BOTH_EMPTY)``;
    exactly one empty returns the finite sweep value with status
    ``ONE_EMPTY`` (the empty side has a zero CDF over the other support's
    span).
    """
    na = len(xa)
    nb = len(xb)

    if na == 0 and nb == 0:
        return 0.0, EMDStatus.BOTH_EMPTY
    if na == 0 or nb == 0:
        status = EMDStatus.ONE_EMPTY
    else:
        status = EMDStatus.OK

    if normalize:
        total_a = math.fsum(wa) if na else 0.0
        total_b = math.fsum(wb) if nb else 0.0
        scale_a = 1.0 / total_a if total_a > 0.0 else 0.0
        scale_b = 1.0 / total_b if total_b > 0.0 else 0.0
    else:
        scale_a = 1.0
        scale_b = 1.0

    i = 0
    j = 0
    cdf_a = 0.0
    cdf_b = 0.0
    distance = 0.0

    while i < na or j < nb:
        if j >= nb or (i < na and xa[i] < xb[j]):
            x = xa[i]
            cdf_a += wa[i] * scale_a
            i += 1
        elif i >= na or xb[j] < xa[i]:
            x = xb[j]
            cdf_b += wb[j] * scale_b
            j += 1
        else:
            x = xa[i]
            cdf_a += wa[i] * scale_a
            cdf_b += wb[j] * scale_b
            i += 1
            j += 1

        if i < na and j < nb:
            next_x = xa[i] if xa[i] < xb[j] else xb[j]
        elif i < na:
            next_x = xa[i]
        elif j < nb:
            next_x = xb[j]
        else:
            break

        gap = next_x - x
        difference = cdf_a - cdf_b
        if difference:
            distance += abs(difference) * gap

    return distance, status


def weighted_quantile(
    xs: Sequence[float],
    ws: Sequence[float],
    q: float,
) -> float:
    """Right-continuous inverse-CDF quantile of a weighted support.

    Returns the smallest coordinate whose cumulative mass fraction is at least
    ``q``.  ``q=0`` returns the minimum support point and ``q=1`` the maximum,
    so tail endpoints are never dropped.  Raises ``ValueError`` on an empty
    support or out-of-range ``q``.
    """
    if not xs:
        raise ValueError("quantile of an empty distribution is undefined")
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"quantile q must be in [0, 1], got {q}")
    total = math.fsum(ws)
    target = q * total
    cumulative = 0.0
    for x, w in zip(xs, ws):
        cumulative += w
        if cumulative >= target:
            return x
    return xs[-1]
