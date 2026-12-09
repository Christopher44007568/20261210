"""Ground-truth reference: full pooled sort and explicit pairwise diffs.

This deliberately uses the textbook complete-sort / O(nx*ny) approach so
the streaming engine can be checked against an independent implementation.
"""
import math

from ranktest.stats import norm_cdf, norm_ppf, norm_sf, mannwhitney_exact_p


def _missing(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def batch_mannwhitney(x, y, alternative="two-sided", alpha=0.05,
                      conf_level=0.95, exact=None, use_continuity=True):
    x_clean = [float(v) for v in x if not _missing(v)]
    y_clean = [float(v) for v in y if not _missing(v)]
    n_missing = len(x) + len(y) - len(x_clean) - len(y_clean)
    n1, n0 = len(x_clean), len(y_clean)
    if n1 == 0 or n0 == 0:
        raise ValueError("empty group")
    pooled = sorted([(v, 1) for v in x_clean] + [(v, 0) for v in y_clean])
    n = n1 + n0
    r1 = 0.0
    tie_term = 0.0
    i = 0
    while i < n:
        j = i + 1
        while j < n and pooled[j][0] == pooled[i][0]:
            j += 1
        t = j - i
        avg = (i + 1 + j) / 2.0
        r1 += sum(avg for k in range(i, j) if pooled[k][1] == 1)
        if t > 1:
            tie_term += t ** 3 - t
        i = j
    has_ties = tie_term > 0
    u_x = r1 - n1 * (n1 + 1) / 2.0
    u_y = n1 * n0 - u_x
    use_exact = exact
    if use_exact is None:
        use_exact = (not has_ties) and n <= 50
    if use_exact and has_ties:
        use_exact = False
    if use_exact:
        method = "exact"
        p = mannwhitney_exact_p(int(round(u_x)), n1, n0, alternative)
        z = float("nan")
        degenerate = False
    else:
        method = "asymptotic"
        var = (n1 * n0 / 12.0) * ((n + 1.0) - tie_term / (n * (n - 1.0)))
        if var <= 0:
            p = float("nan"); z = float("nan"); degenerate = True
        else:
            degenerate = False
            sigma = math.sqrt(var)
            mu = n1 * n0 / 2.0
            diff = u_x - mu
            cc = 0.5 if use_continuity else 0.0
            if alternative == "two-sided":
                adj = math.copysign(cc, diff) if diff else 0.0
                z = (diff - adj) / sigma
                p = min(1.0, 2 * norm_sf(abs(z)))
            elif alternative == "greater":
                adj = cc if diff > 0 else 0.0
                z = (diff - adj) / sigma
                p = norm_sf(z)
            else:
                adj = cc if diff < 0 else 0.0
                z = (diff + adj) / sigma
                p = norm_cdf(z)
    diffs = sorted(xv - yv for xv in x_clean for yv in y_clean)
    m = len(diffs)
    if degenerate:
        est = float("nan"); lo = hi = float("nan")
    else:
        est = diffs[m // 2] if m % 2 else (diffs[m // 2 - 1] + diffs[m // 2]) / 2
        if use_exact:
            from ranktest.api import _exact_ci_index
            k = _exact_ci_index(n1, n0, (1 - conf_level) / 2)
            lo = diffs[k] if 0 <= k < m else float("nan")
            hi = diffs[m - 1 - k] if 0 <= k < m else float("nan")
        else:
            zq = norm_ppf(1 - (1 - conf_level) / 2)
            k = max(0, int(math.floor(m / 2 - zq * math.sqrt(m * (m + 1) / 12))))
            lo, hi = diffs[k], diffs[m - 1 - k]
    reject = None if degenerate else p < alpha
    return {"u_x": u_x, "u_y": u_y, "rank_sum_x": r1, "n1": n1, "n0": n0,
            "n_missing": n_missing, "method": method, "pvalue": p, "z": z,
            "reject": reject, "estimate": est, "ci_low": lo, "ci_high": hi,
            "has_ties": has_ties, "tie_term": tie_term,
            "degenerate": degenerate}
