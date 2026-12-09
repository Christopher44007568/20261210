"""PSI mathematics and per-feature report assembly.

The denominator is always the real number of assigned samples on each side
(``sum(counts)``).  Reported proportions are the raw counts divided by that
denominator; zero handling only affects the logarithm evaluation through an
explicit, configurable policy.  Nothing here merges bins, drops samples or
reshapes the denominator to influence a threshold.
"""

from __future__ import annotations
import math
from typing import Sequence

from .bins import BinScheme
from .model import (
    BIN_BASE_EMPTY,
    BIN_BOTH_EMPTY,
    BIN_CURRENT_EMPTY,
    BIN_POPULATED,
    BIN_STRUCTURAL_EMPTY,
    LEVEL_NON_FINITE,
    LEVEL_STABLE,
    LEVEL_UNSTABLE,
    LEVEL_WATCH,
    ZERO_EPSILON,
    ZERO_SMOOTH,
    ZERO_STRICT,
    BinReport,
    FeaturePSI,
)


def raw_proportions(counts: Sequence[int]) -> list[float]:
    total = sum(counts)
    if total == 0:
        return [0.0 for _ in counts]
    return [count / total for count in counts]


def bin_status(base_count: int, current_count: int, structural: bool) -> str:
    if structural:
        return BIN_STRUCTURAL_EMPTY
    if base_count == 0 and current_count == 0:
        return BIN_BOTH_EMPTY
    if base_count == 0:
        return BIN_BASE_EMPTY
    if current_count == 0:
        return BIN_CURRENT_EMPTY
    return BIN_POPULATED


def classify_level(psi: float, finite: bool, stable_max: float, watch_max: float) -> str:
    if not finite or not math.isfinite(psi):
        return LEVEL_NON_FINITE
    if psi < stable_max:
        return LEVEL_STABLE
    if psi < watch_max:
        return LEVEL_WATCH
    return LEVEL_UNSTABLE


def psi_terms(
    base_counts: Sequence[int],
    current_counts: Sequence[int],
    *,
    policy: str = ZERO_EPSILON,
    epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
) -> tuple[list[float], float, bool, list[float], list[float]]:
    """Compute per-bin PSI contributions and the summed PSI.

    Returns ``(terms, psi, finite, base_props, current_props)``.
    """
    k = len(base_counts)
    if len(current_counts) != k:
        raise ValueError("base/current count vectors must have the same length")
    base_total = sum(base_counts)
    current_total = sum(current_counts)
    base_props = raw_proportions(base_counts)
    current_props = raw_proportions(current_counts)

    if policy not in (ZERO_EPSILON, ZERO_STRICT, ZERO_SMOOTH):
        raise ValueError(f"unknown zero policy: {policy!r}")
    if epsilon <= 0.0 or not math.isfinite(epsilon):
        raise ValueError("epsilon must be a positive finite number")
    if smooth_alpha < 0.0 or not math.isfinite(smooth_alpha):
        raise ValueError("smooth_alpha must be non-negative and finite")

    terms: list[float] = []
    finite = True

    if policy == ZERO_SMOOTH:
        alpha = float(smooth_alpha)
        base_den = base_total + alpha * k
        cur_den = current_total + alpha * k
        p_smooth = [(base_counts[i] + alpha) / base_den for i in range(k)]
        q_smooth = [(current_counts[i] + alpha) / cur_den for i in range(k)]
        for i in range(k):
            terms.append((q_smooth[i] - p_smooth[i]) * math.log(q_smooth[i] / p_smooth[i]))
        psi = math.fsum(terms)
        return terms, psi, finite, base_props, current_props

    for i in range(k):
        p = base_props[i]
        q = current_props[i]
        if policy == ZERO_STRICT:
            if (p == 0.0 and q > 0.0) or (q == 0.0 and p > 0.0):
                # Mathematical PSI diverges when a bin has mass on only one
                # side.  Report +inf explicitly instead of hiding it.
                terms.append(math.inf)
                finite = False
                continue
            if p == 0.0 and q == 0.0:
                terms.append(0.0)
            else:
                terms.append((q - p) * math.log(q / p))
            continue

        # epsilon policy: raw linear difference, floor only the log args.
        p_log = p if p > epsilon else epsilon
        q_log = q if q > epsilon else epsilon
        terms.append((q - p) * math.log(q_log / p_log))

    psi = math.fsum(terms) if finite else math.inf
    if finite and not math.isfinite(psi):
        finite = False
    return terms, psi, finite, base_props, current_props


def build_feature_report(
    name: str,
    scheme: BinScheme,
    base_counts: Sequence[int],
    current_counts: Sequence[int],
    *,
    base_invalid: int = 0,
    current_invalid: int = 0,
    zero_policy: str = ZERO_EPSILON,
    zero_epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
    stable_max: float = 0.10,
    watch_max: float = 0.25,
) -> FeaturePSI:
    terms, psi, finite, base_props, current_props = psi_terms(
        base_counts,
        current_counts,
        policy=zero_policy,
        epsilon=zero_epsilon,
        smooth_alpha=smooth_alpha,
    )

    bins: list[BinReport] = []
    for index in range(scheme.n_bins):
        structural = scheme.is_structural_empty(index)
        status = bin_status(base_counts[index], current_counts[index], structural)
        contribution = terms[index]
        bins.append(
            BinReport(
                index=index,
                lower=scheme.interval_bounds(index)[0],
                upper=scheme.interval_bounds(index)[1],
                interval=scheme.interval_label(index),
                base_count=int(base_counts[index]),
                current_count=int(current_counts[index]),
                base_proportion=base_props[index],
                current_proportion=current_props[index],
                contribution=contribution,
                status=status,
                structural_empty=structural,
            )
        )

    level = classify_level(psi, finite, stable_max, watch_max)
    return FeaturePSI(
        name=name,
        n_bins=scheme.n_bins,
        strategy=scheme.strategy,
        cuts=list(scheme.cuts),
        bins=bins,
        base_total=sum(base_counts),
        current_total=sum(current_counts),
        base_invalid=int(base_invalid),
        current_invalid=int(current_invalid),
        psi=psi,
        psi_finite=finite,
        zero_policy=zero_policy,
        zero_epsilon=zero_epsilon,
        smooth_alpha=smooth_alpha,
        stable_max=stable_max,
        watch_max=watch_max,
        level=level,
    )
