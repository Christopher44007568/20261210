from __future__ import annotations

from typing import Any

from .normalize import PreparedSeries


def analyze_python(series_a: PreparedSeries, series_b: PreparedSeries) -> dict[str, Any]:
    """Independent exact ordered-sweep oracle.

    This implementation deliberately uses ordinary Python sorting and explicit
    integer rational arithmetic.  It is the canonical fallback and the parity
    reference for the C++/ctypes engine.
    """
    values_a = list(series_a.values) if series_a.values is not None else []
    values_b = list(series_b.values) if series_b.values is not None else []
    sorted_a = sorted(values_a)
    sorted_b = sorted(values_b)

    na = len(sorted_a)
    nb = len(sorted_b)
    base: dict[str, Any] = {
        "n_a": na,
        "n_b": nb,
        "missing_a": series_a.missing,
        "missing_b": series_b.missing,
        "raw_count_a": series_a.raw_count,
        "raw_count_b": series_b.raw_count,
        "backend": "python-exact-sort",
    }

    if na == 0 and nb == 0:
        return {
            **base,
            "status": "both_empty",
            "statistic": 0.0,
            "location": None,
            "direction": 0,
            "best_numerator": 0,
            "denominator": 0,
            "positive_numerator": 0,
            "negative_numerator": 0,
            "d_plus_location": None,
            "d_minus_location": None,
            "counts_a_at_location": 0,
            "counts_b_at_location": 0,
        }

    if na == 0 or nb == 0:
        location = sorted_b[-1] if na == 0 else sorted_a[-1]
        direction = -1 if na == 0 else 1
        return {
            **base,
            "status": "one_empty",
            "statistic": 1.0,
            "location": location,
            "direction": direction,
            "best_numerator": 1,
            "denominator": 1,
            "positive_numerator": 1 if direction > 0 else 0,
            "negative_numerator": 1 if direction < 0 else 0,
            "d_plus_location": location if direction > 0 else None,
            "d_minus_location": location if direction < 0 else None,
            "counts_a_at_location": na,
            "counts_b_at_location": nb,
        }

    i = 0
    j = 0
    count_a = 0
    count_b = 0
    best_numerator = -1
    best_location: Any = None
    best_direction = 0
    best_count_a = 0
    best_count_b = 0
    positive_numerator = 0
    positive_location: Any = None
    negative_numerator = 0
    negative_location: Any = None

    while i < na or j < nb:
        if i >= na:
            coordinate = sorted_b[j]
        elif j >= nb:
            coordinate = sorted_a[i]
        elif sorted_a[i] < sorted_b[j]:
            coordinate = sorted_a[i]
        elif sorted_b[j] < sorted_a[i]:
            coordinate = sorted_b[j]
        else:
            coordinate = sorted_a[i]

        start_a = i
        while i < na and sorted_a[i] == coordinate:
            i += 1
        count_a += i - start_a

        start_b = j
        while j < nb and sorted_b[j] == coordinate:
            j += 1
        count_b += j - start_b

        signed_numerator = count_a * nb - count_b * na
        absolute_numerator = abs(signed_numerator)

        if absolute_numerator > best_numerator:
            best_numerator = absolute_numerator
            best_location = coordinate
            best_direction = (
                1 if signed_numerator > 0 else -1 if signed_numerator < 0 else 0
            )
            best_count_a = count_a
            best_count_b = count_b

        if signed_numerator > positive_numerator:
            positive_numerator = signed_numerator
            positive_location = coordinate
        if -signed_numerator > negative_numerator:
            negative_numerator = -signed_numerator
            negative_location = coordinate

    denominator = na * nb
    return {
        **base,
        "status": "ok",
        "statistic": best_numerator / denominator,
        "location": best_location,
        "direction": best_direction,
        "best_numerator": best_numerator,
        "denominator": denominator,
        "positive_numerator": positive_numerator,
        "negative_numerator": negative_numerator,
        "d_plus_location": positive_location if positive_numerator > 0 else None,
        "d_minus_location": negative_location if negative_numerator > 0 else None,
        "counts_a_at_location": best_count_a,
        "counts_b_at_location": best_count_b,
    }
