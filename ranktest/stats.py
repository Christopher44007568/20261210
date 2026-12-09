"""Self-contained statistical primitives (standard library only)."""
import math


def norm_cdf(z):
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def norm_sf(z):
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def norm_ppf(p):
    """Inverse standard-normal CDF via Acklam's rational approximation."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must lie in (0, 1)")
    a = [-3.969683028665376e+01, 2.209460984245205e+02,
         -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02,
         -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01,
         -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01,
         2.445134137142996e+00, 3.754408661907416e+00]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


def _log_combinations(n):
    logc = [0.0] * (n + 1)
    for k in range(1, n + 1):
        logc[k] = logc[k - 1] + math.log(n - k + 1) - math.log(k)
    return logc


def mannwhitney_exact_p(u, n1, n0, alternative):
    """Exact two-sample Wilcoxon (Mann-Whitney) p-value without tie support.

    Distribution of U via the number of subsets of ranks 1..N of size n1
    whose rank sum equals r: u = r - n1*(n1+1)/2.
    """
    n = n1 + n0
    if n <= 0:
        raise ValueError("empty sample")
    logc = _log_combinations(n)
    log_denom = logc[n1]
    r_min = n1 * (n1 + 1) // 2
    r_max = n1 * (2 * n - n1 + 1) // 2
    # dp[j][s] = ways to choose j of the ranks seen so far with sum s
    dp = [dict() for _ in range(n1 + 1)]
    dp[0][0] = 1.0
    for rank in range(1, n + 1):
        for j in range(min(rank, n1), 0, -1):
            for s, ways in dp[j - 1].items():
                dp[j][s + rank] = dp[j].get(s + rank, 0.0) + ways
    dp = dp[n1]
    probs = {}
    for r in range(r_min, r_max + 1):
        uu = r - r_min
        probs[uu] = math.exp(math.log(max(dp.get(r, 0.0), 1e-300)) - log_denom)
    if alternative == "two-sided":
        mu = n1 * n0 / 2.0
        dev = abs(u - mu)
        return min(1.0, sum(p for uu, p in probs.items() if abs(uu - mu) >= dev - 1e-12))
    if alternative == "greater":
        # x shifted above y means large U_x: upper tail.
        return min(1.0, sum(p for uu, p in probs.items() if uu >= u - 1e-12))
    if alternative == "less":
        return min(1.0, sum(p for uu, p in probs.items() if uu <= u + 1e-12))
    raise ValueError("alternative must be two-sided, greater or less")
