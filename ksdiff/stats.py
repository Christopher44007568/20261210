from __future__ import annotations

import math
from typing import Optional


def kolmogorov_survival(lambda_value: float, tolerance: float = 1e-17) -> float:
    """Survival function of the asymptotic Kolmogorov distribution.

    ``P(sup |B(t)| > x) = 2 sum_{k=1}^inf (-1)^(k-1) exp(-2 k^2 x^2)``.
    The series is alternating with monotonically decreasing terms for x > 0,
    so stopping below ``tolerance`` gives a controlled result.
    """
    if lambda_value <= 0.0:
        return 1.0

    scale = 2.0 * lambda_value * lambda_value
    total = 0.0
    k = 1
    while True:
        term = math.exp(-scale * k * k)
        if k & 1:
            total += term
        else:
            total -= term
        if term < tolerance and k > 1:
            break
        k += 1
        if k > 200_000:
            break

    probability = 2.0 * total
    if probability < 0.0:
        return 0.0
    if probability > 1.0:
        return 1.0
    return probability


def asymptotic_ks_pvalue(
    statistic: float,
    n_a: int,
    n_b: int,
    correction: bool = True,
) -> Optional[float]:
    if n_a <= 0 or n_b <= 0 or statistic < 0.0:
        return None
    effective_n = (n_a * n_b) / (n_a + n_b)
    root = math.sqrt(effective_n)
    if correction:
        lambda_value = (root + 0.12 + 0.11 / root) * statistic
    else:
        lambda_value = root * statistic
    return kolmogorov_survival(lambda_value)


def critical_ks_statistic(alpha: float = 0.05, n_a: int = 1, n_b: int = 1) -> float:
    """Asymptotic two-sample critical D (without the finite-sample correction)."""
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    effective_n = (n_a * n_b) / (n_a + n_b)
    return math.sqrt(-math.log(alpha / 2.0) / (2.0 * effective_n))
