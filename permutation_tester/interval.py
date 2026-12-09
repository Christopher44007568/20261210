"""Declared binomial interval estimates for Monte Carlo tail counts."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .errors import InvalidParameterError


@dataclass(frozen=True)
class ConfidenceInterval:
    """A confidence interval with its method and approximation status explicit."""

    method: str
    confidence: float
    lower: float
    upper: float
    count: int
    trials: int
    approximate: bool
    formula: str

    @property
    def half_width(self) -> float:
        return (self.upper - self.lower) * 0.5

    def to_dict(self) -> dict[str, object]:
        return {
            "method": self.method,
            "confidence": self.confidence,
            "lower": self.lower,
            "upper": self.upper,
            "half_width": self.half_width,
            "count": self.count,
            "trials": self.trials,
            "approximate": self.approximate,
            "formula": self.formula,
        }


def normal_ppf(probability: float) -> float:
    """Inverse standard normal CDF using Peter Acklam's rational approximation."""
    if not 0.0 < probability < 1.0:
        raise InvalidParameterError("normal_ppf probability must be strictly between 0 and 1")
    p_low = 0.02425
    p_high = 1.0 - p_low
    lower_coeffs = (
        -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
        -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00,
    )
    lower_den = (
        7.784695709041462e-03, 3.224671290700398e-01,
        2.445134137142996e00, 3.754408661907416e00,
    )
    central_num = (
        -3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
        1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00,
    )
    central_den = (
        -5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
        6.680131188771972e01, -1.328068155288572e01,
    )

    def horner(coeffs: tuple[float, ...], x: float) -> float:
        value = 0.0
        for coefficient in coeffs:
            value = value * x + coefficient
        return value

    if probability < p_low:
        q = math.sqrt(-2.0 * math.log(probability))
        return horner(lower_coeffs, q) / (horner(lower_den, q) * q + 1.0)
    if probability <= p_high:
        q = probability - 0.5
        r = q * q
        return horner(central_num, r) * q / (horner(central_den, r) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - probability))
    return -horner(lower_coeffs, q) / (horner(lower_den, q) * q + 1.0)


def wilson_interval(count: int, trials: int, confidence: float = 0.95) -> ConfidenceInterval:
    """Wilson score interval for a binomial proportion.

    This is a declared large-sample/score approximation, not an exact interval.
    It is used for the Monte Carlo tail probability based on observed extreme
    counts; the permutation p-value itself uses the stated +1 correction.
    """
    if trials <= 0:
        raise InvalidParameterError("trials must be positive for an interval")
    if not 0 <= count <= trials:
        raise InvalidParameterError("count must be between 0 and trials")
    if not 0.0 < confidence < 1.0:
        raise InvalidParameterError("confidence must be strictly between 0 and 1")

    z = normal_ppf(1.0 - (1.0 - confidence) / 2.0)
    proportion = count / trials
    denominator = 1.0 + z * z / trials
    center = (proportion + z * z / (2.0 * trials)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1.0 - proportion) / trials + z * z / (4.0 * trials**2))
        / denominator
    )
    lower = max(0.0, center - margin)
    upper = min(1.0, center + margin)
    return ConfidenceInterval(
        method="wilson_score",
        confidence=confidence,
        lower=lower,
        upper=upper,
        count=count,
        trials=trials,
        approximate=True,
        formula="(p_hat + z^2/(2n) +/- z sqrt(p_hat(1-p_hat)/n + z^2/(4n^2))) / (1 + z^2/n)",
    )


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Numerical Recipes)."""
    max_iterations = 200
    epsilon = 3.0e-14
    tiny = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0

    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    result = d

    for iteration in range(1, max_iterations + 1):
        two_iteration = 2 * iteration
        first = iteration * (b - iteration) * x / ((qam + two_iteration) * (a + two_iteration))
        d = 1.0 + first * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + first / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        result *= d * c

        second = -(a + iteration) * (qab + iteration) * x / (
            (a + two_iteration) * (qap + two_iteration)
        )
        d = 1.0 + second * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + second / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        result *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return result


def regularized_beta_cdf(x: float, a: float, b: float) -> float:
    """Regularized incomplete beta function I_x(a, b)."""
    if not 0.0 <= x <= 1.0:
        raise InvalidParameterError("beta CDF x must be in [0, 1]")
    if a <= 0 or b <= 0:
        raise InvalidParameterError("beta parameters must be positive")
    if x == 0.0:
        return 0.0
    if x == 1.0:
        return 1.0
    log_beta = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    beta_factor = math.exp(log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return beta_factor * _beta_continued_fraction(a, b, x) / a
    return 1.0 - beta_factor * _beta_continued_fraction(b, a, 1.0 - x) / b


def beta_ppf(probability: float, a: float, b: float) -> float:
    """Inverse regularized beta CDF by bisection; used by exact binomial intervals."""
    if not 0.0 < probability < 1.0:
        raise InvalidParameterError("beta ppf probability must be strictly between 0 and 1")
    low, high = 0.0, 1.0
    for _ in range(90):
        middle = (low + high) * 0.5
        if regularized_beta_cdf(middle, a, b) < probability:
            low = middle
        else:
            high = middle
    return (low + high) * 0.5


def clopper_pearson_interval(count: int, trials: int, confidence: float = 0.95) -> ConfidenceInterval:
    """Exact two-sided Clopper-Pearson interval for a binomial proportion."""
    if trials <= 0:
        raise InvalidParameterError("trials must be positive for an interval")
    if not 0 <= count <= trials:
        raise InvalidParameterError("count must be between 0 and trials")
    if not 0.0 < confidence < 1.0:
        raise InvalidParameterError("confidence must be strictly between 0 and 1")
    alpha = 1.0 - confidence
    lower = 0.0 if count == 0 else beta_ppf(alpha / 2.0, count, trials - count + 1)
    upper = 1.0 if count == trials else beta_ppf(1.0 - alpha / 2.0, count + 1, trials - count)
    return ConfidenceInterval(
        method="clopper_pearson",
        confidence=confidence,
        lower=lower,
        upper=upper,
        count=count,
        trials=trials,
        approximate=False,
        formula="Beta^{-1}(alpha/2; k, n-k+1), Beta^{-1}(1-alpha/2; k+1, n-k)",
    )
