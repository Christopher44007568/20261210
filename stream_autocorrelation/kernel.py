"""Autocorrelation curve backends."""

from __future__ import annotations

import math
from array import array
from typing import Sequence

from .native_backend import load_native


def as_double_array(values: Sequence[float]) -> array[float]:
    if isinstance(values, array) and values.typecode == "d":
        return values
    return array("d", (float(value) for value in values))


def pure_correlation_curve(
    values: Sequence[float], observed: Sequence[bool], max_lag: int
) -> tuple[list[float], list[int]]:
    """Deterministic reference implementation used by tests and fallback."""

    n = len(values)
    correlations: list[float] = []
    counts: list[int] = []
    for lag in range(1, max_lag + 1):
        sum_left = 0.0
        sum_right = 0.0
        sum_left_sq = 0.0
        sum_right_sq = 0.0
        sum_product = 0.0
        pairs = 0
        for i in range(n - lag):
            if not observed[i] or not observed[i + lag]:
                continue
            left = float(values[i])
            right = float(values[i + lag])
            pairs += 1
            sum_left += left
            sum_right += right
            sum_left_sq += left * left
            sum_right_sq += right * right
            sum_product += left * right
        counts.append(pairs)
        if pairs < 2:
            correlations.append(math.nan)
            continue
        count = float(pairs)
        centered_left_sq = sum_left_sq - sum_left * sum_left / count
        centered_right_sq = sum_right_sq - sum_right * sum_right / count
        centered_cov = sum_product - sum_left * sum_right / count
        denominator = math.sqrt(max(0.0, centered_left_sq * centered_right_sq))
        if denominator <= 0.0 or not math.isfinite(centered_cov):
            correlations.append(math.nan)
        else:
            value = centered_cov / denominator
            correlations.append(max(-1.0, min(1.0, value)))
    return correlations, counts


def correlation_curve(
    values: Sequence[float],
    observed: Sequence[bool],
    max_lag: int,
    *,
    backend: str = "auto",
) -> tuple[list[float], list[int], str]:
    """Return Pearson lag correlations and valid pair counts.

    ``backend="native"`` forces the C kernel; ``"python"`` forces the
    reference loop.  ``"auto"`` uses the prebuilt/loadable C kernel and falls
    back to the pure-Python implementation.
    """

    if max_lag <= 0:
        raise ValueError("max_lag must be positive")
    if len(values) != len(observed):
        raise ValueError("values and observed masks must have equal length")

    if backend in ("auto", "native"):
        lib = load_native(autobuild=False)
        if lib is not None:
            try:
                import ctypes

                value_array = as_double_array(values)
                mask_array = bytearray(bool(item) for item in observed)
                n = len(value_array)
                out = (ctypes.c_double * max_lag)()
                pair_out = (ctypes.c_longlong * max_lag)()
                value_ptr = (ctypes.c_double * n).from_buffer(value_array)
                mask_ptr = (ctypes.c_ubyte * n).from_buffer(mask_array)
                rc = lib.sac_correlate_ordered(
                    value_ptr, mask_ptr, n, max_lag, out, pair_out
                )
                if rc == 0:
                    return (
                        [float(out[i]) for i in range(max_lag)],
                        [int(pair_out[i]) for i in range(max_lag)],
                        "ctypes:sac_kernel",
                    )
            except (OSError, ValueError, TypeError):
                if backend == "native":
                    raise
    if backend == "native":
        raise RuntimeError("native autocorrelation backend is unavailable")
    correlations, counts = pure_correlation_curve(values, observed, max_lag)
    return correlations, counts, "python"
