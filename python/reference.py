"""High-precision independent reference for the rate-interval estimator.

This module uses only the Python standard library ``decimal`` module (80 digit
context) and an independent port of the regularized incomplete-beta continued
fraction plus bisection quantile inversion. It is the fixed-order high-precision
benchmark that the Rust implementation is checked against by ``acceptance.py``.

The statistical contract is:

* weighted Bernoulli events with first-seen-wins event identity dedup;
* Beta prior ``Beta(prior_alpha, prior_beta)`` (default uniform Beta(1,1));
* posterior ``Beta(a0 + W_success, b0 + W_failure)``;
* central credible interval at level ``confidence`` with quantiles
  ``I^{-1}_{(1-c)/2}`` and ``I^{-1}_{1-(1-c)/2}``.
"""

from __future__ import annotations

from decimal import Decimal, getcontext
from typing import Iterable, Sequence

getcontext().prec = 80

D = Decimal
PI = D(
    "3.14159265358979323846264338327950288419716939937510"
    "58209749445923078164062862089986280348253421170679"
)
LN2 = D("0.69314718055994530941723212145817656807550013436026")

LANCZOS_COEF = [
    D("0.99999999999980993"),
    D("676.5203681218851"),
    D("-1259.1392167224028"),
    D("771.32342877765313"),
    D("-176.61502916214059"),
    D("12.507343278686905"),
    D("-0.13857109526572012"),
    D("9.9843695780195716e-6"),
    D("1.5056327351493116e-7"),
]


def ln_gamma(x: Decimal) -> Decimal:
    """``ln Gamma(x)`` via the g=7 Lanczos expansion. Call with ``x >= 0.5``."""
    z = x - D(1)
    series = LANCZOS_COEF[0]
    for index, coef in enumerate(LANCZOS_COEF[1:], start=1):
        series += coef / (z + D(index))
    t = z + D("7.5")
    return D("0.5") * (D(2) * PI).ln() + (z + D("0.5")) * t.ln() - t + series.ln()


def ln_beta(a: Decimal, b: Decimal) -> Decimal:
    return ln_gamma(a) + ln_gamma(b) - ln_gamma(a + b)


def betacf(a: Decimal, b: Decimal, x: Decimal) -> Decimal:
    """Modified Lentz continued fraction for the incomplete beta factor."""
    max_iter = 400
    eps = D("1e-55")
    fpmin = D("1e-120")

    qab = a + b
    qap = a + D(1)
    qam = a - D(1)

    c = D(1)
    d = D(1) - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = D(1) / d
    h = d

    for m in range(1, max_iter + 1):
        mf = D(m)
        m2 = D(2) * mf
        aa = mf * (b - mf) * x / ((qam + m2) * (a + m2))

        d = D(1) + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = D(1) + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = D(1) / d
        h *= d * c

        aa = -(a + mf) * (qab + mf) * x / ((a + m2) * (qap + m2))
        d = D(1) + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = D(1) + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = D(1) / d
        delta = d * c
        h *= delta

        if abs(delta - D(1)) < eps:
            return h
    return h


def beta_cdf(p_x: Decimal, a: Decimal, b: Decimal) -> Decimal:
    """Regularized incomplete beta ``I_x(a, b)``."""
    x = p_x
    if x <= 0:
        return D(0)
    if x >= 1:
        return D(1)
    log_beta = ln_beta(a, b)
    if x < (a + 1) / (a + b + 2):
        log_prefactor = a * x.ln() + b * (D(1) - x).ln() - log_beta
        prefactor = log_prefactor.exp()
        cf = betacf(a, b, x)
        value = prefactor * cf / a
    else:
        # I_x(a,b) = 1 - I_{1-x}(b,a); evaluate the stable lower tail.
        y = D(1) - x
        log_prefactor = b * y.ln() + a * (D(1) - y).ln() - log_beta
        prefactor = log_prefactor.exp()
        cf = betacf(b, a, y)
        tail = prefactor * cf / b
        value = D(1) - tail
    if value < 0:
        return D(0)
    if value > 1:
        return D(1)
    return value


def gamma_lower_p(s: Decimal, x: Decimal) -> Decimal:
    """Regularized lower incomplete gamma ``P(s, x)`` (Gamma CDF), Decimal."""
    if x <= 0:
        return D(0)
    gln = ln_gamma(s)
    if x < s + 1:
        ap = s
        delta = D(1) / s
        total = delta
        for _ in range(600):
            ap += 1
            delta *= x / ap
            total += delta
            if abs(delta) < abs(total) * D("1e-70"):
                break
        value = total * (-x + s * x.ln() - gln).exp()
        return max(D(0), min(D(1), value))
    q = gamma_upper_q(s, x, gln)
    return max(D(0), min(D(1), D(1) - q))


def gamma_upper_q(s: Decimal, x: Decimal, gln_s: Decimal) -> Decimal:
    """Regularized upper incomplete gamma ``Q(s, x)`` via the NR CF."""
    fpmin = D("1e-120")
    b = x + D(1) - s
    c = D("1e300")
    d = D(1) / b
    h = d
    for i in range(1, 600):
        mf = D(i)
        an = -mf * (mf - s)
        b += 2
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = D(1) / d
        delta = d * c
        h *= delta
        if abs(delta - D(1)) < D("1e-60"):
            break
    return (-x + s * x.ln() - gln_s + h.ln()).exp()


def gamma_ppf(p: Decimal, s: Decimal) -> Decimal:
    """Gamma quantile by bracket expansion and Decimal bisection."""
    low = D(0)
    high = max(s + D(40) * s.sqrt() + D(10), D(1))
    for _ in range(80):
        if gamma_lower_p(s, high) >= p:
            break
        high *= 2
    for _ in range(100):
        mid = (low + high) / 2
        if gamma_lower_p(s, mid) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def _bisect_beta_in_bracket(
    p: Decimal, a: Decimal, b: Decimal, low: Decimal, high: Decimal, iterations: int = 110
) -> Decimal:
    for _ in range(iterations):
        mid = (low + high) / 2
        cdf = beta_cdf(mid, a, b)
        if cdf < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def beta_quantile(p: Decimal, a: Decimal, b: Decimal, iterations: int = 110) -> Decimal:
    """Inverse Beta CDF at probability ``p`` in 80-digit Decimal.

    Extreme-ratio and large-balanced regimes use a seeded tight bracket so the
    continued fraction is only evaluated near the solution; the well-conditioned
    middle regime uses full-range bisection.
    """
    if p <= 0:
        return D(0)
    if p >= 1:
        return D(1)
    # Exact stable forms for the sparse extremes.
    if a == D(1):
        return _beta1_quantile(p, b)
    if b == D(1):
        return (p.ln() / a).exp()

    ratio = max(a, b) / min(a, b)
    if ratio > D("1e4") and min(a, b) < D(1000):
        if a <= b:
            gamma_q = gamma_ppf(p, a)
            center = gamma_q / b
            low = max(D(0), center / 8)
            high = min(D(1), center * 8)
        else:
            gamma_q = gamma_ppf(D(1) - p, b)
            center = D(1) - gamma_q / a
            distance = max(D(1) - center, D("1e-80"))
            low = max(D(0), D(1) - distance * 8)
            high = min(D(1), D(1) - distance / 8)
        for _ in range(16):
            if beta_cdf(low, a, b) < p <= beta_cdf(high, a, b):
                break
            low = max(D(0), low / 2)
            high = min(D(1), high * 2)
        return _bisect_beta_in_bracket(p, a, b, low, high, iterations)

    if min(a, b) >= D("100000"):
        # Seed near the moment-based normal quantile; Decimal bisection then
        # refines the exact Beta CDF inside a tight bracket.
        import math
        from statistics import NormalDist

        af, bf = float(a), float(b)
        total = af + bf
        mean = af / total
        sd = math.sqrt(af * bf / (total * total * (total + 1.0)))
        z = NormalDist().inv_cdf(float(p))
        center = D(repr(mean + sd * z))
        half = D(repr(max(sd * 20.0, 1e-300)))
        low = max(D(0), center - half)
        high = min(D(1), center + half)
        return _bisect_beta_in_bracket(p, a, b, low, high, iterations)

    low = D(0)
    high = D(1)
    for _ in range(iterations):
        mid = (low + high) / D(2)
        if beta_cdf(mid, a, b) < p:
            low = mid
        else:
            high = mid
    return (low + high) / D(2)


def _beta1_quantile(p: Decimal, b: Decimal) -> Decimal:
    # Beta(1, b): q = 1 - (1-p)^(1/b), evaluated in log space.
    return D(1) - ((D(1) - p).ln() / b).exp()


def central_interval(
    level: Decimal | float | str = D("0.95"),
    a: Decimal = D(1),
    b: Decimal = D(1),
) -> tuple[Decimal, Decimal]:
    level_d = level if isinstance(level, Decimal) else D(str(level))
    tail = (D(1) - level_d) / D(2)
    lower = beta_quantile(tail, a, b)
    upper = beta_quantile(D(1) - tail, a, b)
    if lower > upper:
        lower, upper = upper, lower
    return lower, upper


def as_decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        # Shortest repr recovers the generated token (e.g. 1e18, 0.125).
        return D(repr(value))
    return D(str(value))


def evaluate(
    records: Iterable[tuple],
    prior_alpha=D(1),
    prior_beta=D(1),
    confidence=D("0.95"),
) -> dict:
    """Run the reference pipeline over fixed-order ``(event_id, success, weight)``.

    Dedup is first-seen-wins on the raw event identity; weights are summed in
    the given order at 80-digit precision.
    """
    prior_a = as_decimal(prior_alpha)
    prior_b = as_decimal(prior_beta)
    level = confidence if isinstance(confidence, Decimal) else D(str(confidence))

    seen: dict = {}
    records_seen = 0
    duplicate_records = 0
    success_events = 0
    failure_events = 0
    weighted_success = D(0)
    weighted_failure = D(0)

    for event_id, success, weight in records:
        records_seen += 1
        key = str(event_id)
        w = as_decimal(weight)
        if key in seen:
            duplicate_records += 1
            continue
        seen[key] = (bool(success), w)
        if bool(success):
            success_events += 1
            weighted_success += w
        else:
            failure_events += 1
            weighted_failure += w

    alpha = prior_a + weighted_success
    beta = prior_b + weighted_failure
    mean = alpha / (alpha + beta)
    lower, upper = central_interval(level, alpha, beta)
    tail = (D(1) - level) / D(2)

    return {
        "records_seen": records_seen,
        "duplicate_records": duplicate_records,
        "unique_events": len(seen),
        "success_events": success_events,
        "failure_events": failure_events,
        "weighted_success": weighted_success,
        "weighted_failure": weighted_failure,
        "alpha": alpha,
        "beta": beta,
        "posterior_mean": mean,
        "lower": lower,
        "upper": upper,
        "tail_probability": tail,
    }


def decimal_to_float(value: Decimal) -> float:
    return float(value)


def max_relative_error(actual: float, expected: Decimal) -> float:
    """Relative error against a Decimal reference, with a floor for zero."""
    expected_f = float(expected)
    if expected_f == 0.0:
        return abs(actual)
    return abs(actual - expected_f) / abs(expected_f)
