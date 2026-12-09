"""Public streaming Mann-Whitney / Wilcoxon rank-sum API.

Ingest data block by block; final statistics are computed from the merged
order and are bit-for-bit identical to sorting the complete pooled sample
once. Missing values are never coerced to zero.
"""
import math

from .stats import norm_cdf, norm_ppf, norm_sf, mannwhitney_exact_p

EXACT_SIZE_LIMIT = 50


class RankTestError(ValueError):
    """Raised when a two-sample rank test cannot be formed."""


class Result:
    __slots__ = (
        "u_x", "u_y", "rank_sum_x", "n1", "n0", "n_missing",
        "method", "alternative", "alpha", "z", "pvalue", "reject",
        "estimate", "ci_low", "ci_high", "conf_level",
        "has_ties", "tie_term", "degenerate", "warnings",
    )

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))
        if self.warnings is None:
            self.warnings = []

    def to_dict(self):
        return {s: getattr(self, s) for s in self.__slots__}

    def __repr__(self):
        return (
            "Result(method=%r, alternative=%r, U_x=%s, n1=%d, n0=%d, "
            "pvalue=%s, reject=%r, CI=(%s, %s))"
            % (self.method, self.alternative, self.u_x, self.n1, self.n0,
               _fmt(self.pvalue), self.reject, _fmt(self.ci_low),
               _fmt(self.ci_high))
        )


def _fmt(x):
    return "nan" if x is None or (isinstance(x, float) and math.isnan(x)) else str(x)


def _make_engine(engine):
    if engine == "python":
        from .engine_py import PythonRankEngine
        return PythonRankEngine()
    if engine == "c":
        from .engine_c import CRankEngine
        return CRankEngine()
    if engine == "auto":
        try:
            from .engine_c import CRankEngine
            return CRankEngine()
        except Exception:
            from .engine_py import PythonRankEngine
            return PythonRankEngine()
    raise ValueError("engine must be 'auto', 'c' or 'python'")


class MannWhitneyStream:
    """Incremental two-sample Mann-Whitney U accumulator.

    Parameters
    ----------
    alternative : {'two-sided', 'greater', 'less'}
        Direction of the alternative for x relative to y.
    alpha : float
        Significance level for the reject decision.
    conf_level : float
        Confidence level for the Hodges-Lehmann shift interval.
    engine : {'auto', 'c', 'python'}
        Compute backend. 'auto' uses the compiled C engine when available.
    missing : {'drop', 'raise'}
        Missing values (None or NaN) are dropped by default and counted in
        ``Result.n_missing``. They are never treated as zero.
    exact : bool or None
        Force exact or asymptotic inference. None selects the exact test
        when there are no ties and the pooled size is <= 50.
    use_continuity : bool
        Apply continuity correction to the asymptotic statistic.
    """

    def __init__(self, alternative="two-sided", alpha=0.05, conf_level=0.95,
                 engine="auto", missing="drop", exact=None,
                 use_continuity=True):
        if alternative not in ("two-sided", "greater", "less"):
            raise ValueError("alternative must be 'two-sided', 'greater' or 'less'")
        if missing not in ("drop", "raise"):
            raise ValueError("missing must be 'drop' or 'raise'")
        if not 0.0 < alpha < 1.0:
            raise ValueError("alpha must lie in (0, 1)")
        if not 0.0 < conf_level < 1.0:
            raise ValueError("conf_level must lie in (0, 1)")
        self.alternative = alternative
        self.alpha = float(alpha)
        self.conf_level = float(conf_level)
        self.missing_policy = missing
        self.exact = exact
        self.use_continuity = use_continuity
        self._engine = _make_engine(engine)
        self._closed = False

    @property
    def engine_name(self):
        return self._engine.name

    @property
    def n_observed(self):
        return self._engine.n_total

    @property
    def n_missing(self):
        return self._engine.n_missing

    def add_block(self, x, y):
        """Append one shard. x and y are the two groups' observations."""
        if self._closed:
            raise RuntimeError("stream already finalized")
        x = list(x)
        y = list(y)
        if self.missing_policy == "raise":
            for v in tuple(x) + tuple(y):
                if v is None or (isinstance(v, float) and math.isnan(v)):
                    raise RankTestError("missing value encountered and missing='raise'")
        self._engine.add_block(x, y)
        return self

    def result(self):
        self._engine.finalize()
        self._closed = True
        st = self._engine.stats()
        n1, n0 = st["n1"], st["n0"]
        warnings = []
        n_missing = self._engine.n_missing
        if n_missing:
            warnings.append("%d missing value(s) excluded (never treated as zero)"
                            % n_missing)

        if n1 == 0 or n0 == 0:
            raise RankTestError(
                "two-sample rank test requires at least one non-missing "
                "observation in each group (got n_x=%d, n_y=%d, missing=%d)"
                % (n1, n0, n_missing))

        n = n1 + n0
        r1 = st["rank_sum_x"]
        u_x = r1 - n1 * (n1 + 1) / 2.0
        u_y = n1 * n0 - u_x
        has_ties = st["tie_term"] > 0.0
        degenerate = False

        use_exact = self.exact
        if use_exact is None:
            use_exact = (not has_ties) and n <= EXACT_SIZE_LIMIT
        if use_exact and has_ties:
            warnings.append("exact p-value undefined with ties; "
                            "falling back to tie-corrected asymptotic test")
            use_exact = False

        mu = n1 * n0 / 2.0
        if use_exact:
            method = "exact"
            pvalue = mannwhitney_exact_p(int(round(u_x)), n1, n0,
                                         self.alternative)
            z = float("nan")
        else:
            method = "asymptotic"
            if n > 1:
                variance = (n1 * n0 / 12.0) * (
                    (n + 1.0) - st["tie_term"] / (n * (n - 1.0)))
            else:
                variance = 0.0
            if variance <= 0.0:
                degenerate = True
                pvalue = float("nan")
                z = float("nan")
                warnings.append(
                    "zero variance after tie correction (e.g. all-constant "
                    "data): asymptotic p-value is undefined")
            else:
                sigma = math.sqrt(variance)
                diff = u_x - mu
                cc = 0.5 if self.use_continuity else 0.0
                if self.alternative == "two-sided":
                    adj = math.copysign(cc, diff) if diff != 0.0 else 0.0
                    z = (diff - adj) / sigma
                    pvalue = min(1.0, 2.0 * norm_sf(abs(z)))
                elif self.alternative == "greater":
                    adj = cc if diff > 0.0 else 0.0
                    z = (diff - adj) / sigma
                    pvalue = norm_sf(z)
                else:
                    adj = cc if diff < 0.0 else 0.0
                    z = (diff + adj) / sigma
                    pvalue = norm_cdf(z)

        estimate = float("nan")
        ci_low = ci_high = float("nan")
        if not degenerate:
            xs = self._engine.group_values(1)
            ys = self._engine.group_values(0)
            estimate, ci_low, ci_high = self._shift_interval(
                xs, ys, use_exact, warnings)

        reject = None if degenerate else bool(pvalue < self.alpha)
        if degenerate:
            warnings.append("significance decision undefined for degenerate "
                            "zero-variance sample; reject=None")

        return Result(
            u_x=u_x, u_y=u_y, rank_sum_x=r1, n1=n1, n0=n0,
            n_missing=n_missing, method=method,
            alternative=self.alternative, alpha=self.alpha, z=z,
            pvalue=pvalue, reject=reject, estimate=estimate,
            ci_low=ci_low, ci_high=ci_high, conf_level=self.conf_level,
            has_ties=has_ties, tie_term=st["tie_term"],
            degenerate=degenerate, warnings=warnings)

    def _shift_interval(self, xs, ys, use_exact, warnings):
        """Hodges-Lehmann shift estimator and rank-based confidence bounds.

        Pairwise differences x_i - y_j are never materialized: order
        statistics are located by binary search over an O(nx log ny)
        difference counter (native C when available), so memory stays linear
        in the sample size.
        """
        n_pairs = len(xs) * len(ys)
        alpha = 1.0 - self.conf_level
        if use_exact:
            k = _exact_ci_index(len(xs), len(ys), alpha / 2.0)
            if k < 0:
                warnings.append("sample too small for an exact confidence "
                                "interval at level %.3f" % self.conf_level)
                k_lo = -1
            else:
                k_lo = max(0, k)
        else:
            z = norm_ppf(1.0 - alpha / 2.0)
            k = int(math.floor(n_pairs / 2.0 -
                               z * math.sqrt(n_pairs * (n_pairs + 1.0) / 12.0)))
            k_lo = max(k, 0)
        k_lo = min(k_lo, n_pairs // 2) if k_lo >= 0 else -1

        if hasattr(self._engine, "hl_interval"):
            return self._engine.hl_interval(xs, ys, k_lo)
        return _py_hl_interval(xs, ys, self._engine, k_lo)


def _py_kth_diff(xs, ys, engine, k):
    lo_edge = xs[0] - ys[-1]
    hi_edge = xs[-1] - ys[0]
    lo, hi = lo_edge, hi_edge
    for _ in range(42):
        mid = (lo + hi) / 2.0
        if mid == lo or mid == hi:
            break
        if engine.count_diff_le(xs, ys, mid) >= k + 1:
            hi = mid
        else:
            lo = mid
    return _snap_down(xs, ys, lo)


def _py_hl_interval(xs, ys, engine, k_lo):
    n_pairs = len(xs) * len(ys)
    if n_pairs % 2 == 1:
        estimate = _py_kth_diff(xs, ys, engine, n_pairs // 2)
    else:
        estimate = (_py_kth_diff(xs, ys, engine, n_pairs // 2 - 1) +
                    _py_kth_diff(xs, ys, engine, n_pairs // 2)) / 2.0
    if k_lo < 0:
        return estimate, float("nan"), float("nan")
    ci_low = _py_kth_diff(xs, ys, engine, k_lo)
    ci_high = _py_kth_diff(xs, ys, engine, n_pairs - 1 - k_lo)
    return estimate, ci_low, ci_high


def _snap_down(xs, ys, lo):
    """Smallest actual pairwise difference strictly above threshold lo."""
    import bisect
    best = None
    for xv in xs:
        idx = bisect.bisect_right(ys, xv - lo) - 1
        if idx >= 0:
            cand = xv - ys[idx]
            if best is None or cand < best:
                best = cand
    if best is None:
        best = xs[-1] - ys[0]
    return best


def _exact_ci_index(n1, n0, half_alpha):
    """Largest k with P(U <= k) <= half_alpha under the exact null."""
    n = n1 + n0
    r_min = n1 * (n1 + 1) // 2
    # dp[j][s] = ways to choose j distinct ranks from those seen so far
    # whose rank sum is s. Only the n1 layer is needed at the end.
    dp = [dict() for _ in range(n1 + 1)]
    dp[0][0] = 1.0
    for rank in range(1, n + 1):
        for j in range(min(rank, n1), 0, -1):
            for s, ways in dp[j - 1].items():
                dp[j][s + rank] = dp[j].get(s + rank, 0.0) + ways
    dp = dp[n1]
    total = sum(dp.values())
    k = -1
    cum = 0.0
    r_max = n1 * (2 * n - n1 + 1) // 2
    for r in range(r_min, r_max + 1):
        u = r - r_min
        prob = dp.get(r, 0.0) / total
        if cum + prob <= half_alpha + 1e-15:
            cum += prob
            k = u
        else:
            break
    return k


def mannwhitneyu(x, y, alternative="two-sided", alpha=0.05, conf_level=0.95,
                 engine="auto", missing="drop", exact=None,
                 use_continuity=True):
    """One-shot convenience wrapper around :class:`MannWhitneyStream`."""
    stream = MannWhitneyStream(
        alternative=alternative, alpha=alpha, conf_level=conf_level,
        engine=engine, missing=missing, exact=exact,
        use_continuity=use_continuity)
    stream.add_block(x, y)
    return stream.result()
