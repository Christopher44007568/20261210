"""Fast deterministic quantiles with NumPy-compatible linear interpolation."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from .errors import QuantileError

VALID_METHODS = frozenset({"linear", "lower", "higher", "nearest", "midpoint"})


def quantile(
    values: Sequence[float] | Iterable[float],
    q: float = 0.95,
    method: str = "linear",
    *,
    copy: bool = True,
) -> float:
    """Return the ``q`` quantile.

    ``method="linear"`` uses ``position = (n - 1) * q`` and linear interpolation
    between the adjacent order statistics, matching NumPy's default
    ``quantile(..., method="linear")``.  The default copies and sorts the input;
    pass ``copy=False`` only when the caller accepts in-place sorting of a list.
    """
    if not isinstance(q, (int, float)) or isinstance(q, bool) or not math.isfinite(float(q)):
        raise QuantileError("q must be a finite number in [0, 1]")
    q = float(q)
    if not 0.0 <= q <= 1.0:
        raise QuantileError("q must be in [0, 1]")
    if method not in VALID_METHODS:
        raise QuantileError(f"unknown quantile method {method!r}; expected one of {sorted(VALID_METHODS)}")

    if copy or not isinstance(values, list):
        ordered = list(values)
    else:
        ordered = values
    if not ordered:
        raise QuantileError("cannot compute a quantile of an empty sequence")
    try:
        ordered.sort()
    except TypeError as exc:
        raise QuantileError("quantile input contains non-orderable or non-numeric values") from exc

    n = len(ordered)
    if q == 0.0:
        result: float = ordered[0]
    elif q == 1.0:
        result = ordered[-1]
    else:
        position = (n - 1) * q
        lower_index = math.floor(position)
        upper_index = math.ceil(position)
        try:
            if lower_index == upper_index:
                result = ordered[lower_index]
            else:
                lower = ordered[lower_index]
                upper = ordered[upper_index]
                fraction = position - lower_index
                if method == "linear":
                    result = lower * (1.0 - fraction) + upper * fraction
                elif method == "lower":
                    result = lower
                elif method == "higher":
                    result = upper
                elif method == "nearest":
                    result = lower if fraction < 0.5 else upper
                else:
                    result = (lower + upper) * 0.5
        except TypeError as exc:
            raise QuantileError("quantile input contains non-numeric values") from exc

    try:
        finite_result = float(result)
    except (TypeError, ValueError) as exc:
        raise QuantileError("quantile result is not numeric") from exc
    if not math.isfinite(finite_result):
        raise QuantileError("quantile result is NaN or infinity; clean NaN/infinite inputs first")
    return finite_result


def quantile_95(values: Sequence[float] | Iterable[float]) -> float:
    """Convenience wrapper for the required 95th percentile."""
    return quantile(values, 0.95, method="linear")
