"""Adjusted agreement metrics over a sparse contingency table.

Both metrics follow the reference definitions used by scikit-learn:

* Adjusted Rand Index (Hubert & Arabie), computed with exact integer
  pair counts -- no rounding is applied anywhere, so no difference can
  be hidden by limited precision.
* Adjusted Mutual Information (Vinh et al.) with the arithmetic-mean
  normalizer and the hypergeometric expected MI.

Degenerate partitions are handled explicitly: two identical partitions
(including two empty or two single-cluster partitions) are a perfect
match and score 1.0 -- they are never reported as random agreement.
"""

from math import exp, lgamma, log, sqrt
from sys import float_info

_EPS = float_info.epsilon

try:
    import numpy as _np
except ImportError:  # pragma: no cover - depends on environment
    _np = None

# Hypergeometric probability mass below this threshold is negligible for
# the expected-MI sum (each dropped term moves E[MI] by far less than
# 1e-15 even after summation over all margin pairs).
_TAIL_LOG = log(1e-24)


def _comb2(count):
    return count * (count - 1) // 2


def adjusted_rand_index(contingency):
    """Adjusted Rand Index from a :class:`SparseContingency`.

    Uses exact integer arithmetic for all pair counts; only the final
    ratio is a floating-point division.
    """
    cells = contingency.cells
    n = contingency.n
    tp = sum(_comb2(count) for count in cells.values())
    sum_rows = sum(_comb2(margin) for margin in contingency.row_margins)
    sum_cols = sum(_comb2(margin) for margin in contingency.col_margins)
    fp = sum_cols - tp
    fn = sum_rows - tp
    tn = _comb2(n) - tp - fp - fn
    # Empty data or full agreement (up to label permutation): perfect match.
    if fn == 0 and fp == 0:
        return 1.0
    numerator = 2 * (tp * tn - fn * fp)
    denominator = (tp + fn) * (fn + tn) + (tp + fp) * (fp + tn)
    return numerator / denominator


def _entropy(margins, n):
    if len(margins) <= 1:
        return 0.0
    log_n = log(n)
    return -sum((margin / n) * (log(margin) - log_n) for margin in margins)


def _mutual_information(contingency):
    n = contingency.n
    log_n = log(n)
    row_margins = contingency.row_margins
    col_margins = contingency.col_margins
    total = 0.0
    for (row, col), count in contingency.cells.items():
        weight = count / n
        log_outer = -log(row_margins[row] * col_margins[col]) + 2.0 * log_n
        term = weight * (log(count) - log_n) + weight * log_outer
        if abs(term) >= _EPS:
            total += term
    return max(total, 0.0)


def _log_hypergeom_mode(mode, row_size, col_size, n):
    """log P(X = mode) for the hypergeometric intersection size."""
    return (
        lgamma(row_size + 1)
        + lgamma(col_size + 1)
        + lgamma(n - row_size + 1)
        + lgamma(n - col_size + 1)
        - lgamma(n + 1)
        - lgamma(mode + 1)
        - lgamma(row_size - mode + 1)
        - lgamma(col_size - mode + 1)
        - lgamma(n - row_size - col_size + mode + 1)
    )


def _pair_support(row_size, col_size, n):
    lo = row_size + col_size - n
    if lo < 1:
        lo = 1
    hi = row_size if row_size < col_size else col_size
    return lo, hi


def _initial_half_width(row_size, col_size, n):
    if n <= 1:
        return 64
    p = col_size / n
    var = row_size * p * (1.0 - p) * (n - row_size) / (n - 1)
    return int(16.0 * sqrt(var)) + 64


def _emi_pair_scalar(row_size, col_size, n, log_n, log_row_col):
    """E[MI] contribution of one (row, col) margin pair, pure Python."""
    lo, hi = _pair_support(row_size, col_size, n)
    if hi < lo:
        return 0.0
    mode = (row_size + 1) * (col_size + 1) // (n + 2)
    mode = min(max(mode, lo), hi)
    logp_mode = _log_hypergeom_mode(mode, row_size, col_size, n)
    total = 0.0

    def term(x, logp):
        return (x / n) * (log_n + log(x) - log_row_col) * exp(logp)

    if logp_mode >= _TAIL_LOG:
        total += term(mode, logp_mode)
    # Walk upward from the mode.
    logp = logp_mode
    x = mode
    while x < hi:
        logp += log((col_size - x) * (row_size - x)) - log(
            (x + 1) * (n - row_size - col_size + x + 1)
        )
        x += 1
        if logp < _TAIL_LOG:
            break
        total += term(x, logp)
    # Walk downward from the mode.
    logp = logp_mode
    x = mode
    while x > lo:
        logp += log(x * (n - row_size - col_size + x)) - log(
            (col_size - x + 1) * (row_size - x + 1)
        )
        x -= 1
        if logp < _TAIL_LOG:
            break
        total += term(x, logp)
    return total


def _emi_pair_numpy(row_size, col_size, n, log_n, log_row_col):
    """E[MI] contribution of one (row, col) margin pair, vectorized."""
    lo, hi = _pair_support(row_size, col_size, n)
    if hi < lo:
        return 0.0
    mode = (row_size + 1) * (col_size + 1) // (n + 2)
    mode = min(max(mode, lo), hi)
    logp_mode = _log_hypergeom_mode(mode, row_size, col_size, n)
    half = _initial_half_width(row_size, col_size, n)
    while True:
        wlo = max(lo, mode - half)
        whi = min(hi, mode + half)
        up_t = _np.arange(mode, whi, dtype=_np.float64)
        log_r_up = _np.log((col_size - up_t) * (row_size - up_t)) - _np.log(
            (up_t + 1.0) * (n - row_size - col_size + up_t + 1.0)
        )
        down_t = _np.arange(mode, wlo, -1, dtype=_np.float64)
        log_r_dn = _np.log(down_t * (n - row_size - col_size + down_t)) - _np.log(
            (col_size - down_t + 1.0) * (row_size - down_t + 1.0)
        )
        parts = []
        if wlo < mode:
            parts.append((logp_mode + _np.cumsum(log_r_dn))[::-1])
        parts.append([logp_mode])
        if whi > mode:
            parts.append(logp_mode + _np.cumsum(log_r_up))
        logp = _np.concatenate(parts)
        x = _np.arange(wlo, whi + 1, dtype=_np.float64)
        mask = logp >= _TAIL_LOG
        total = float(
            _np.sum(
                (x[mask] / n)
                * (log_n + _np.log(x[mask]) - log_row_col)
                * _np.exp(logp[mask])
            )
        )
        # Certified truncation: only accept the window once the mass at
        # both edges inside the support is negligible.
        edge_ok = True
        if wlo > lo and _log_hypergeom_mode(wlo, row_size, col_size, n) >= _TAIL_LOG:
            edge_ok = False
        if whi < hi and _log_hypergeom_mode(whi, row_size, col_size, n) >= _TAIL_LOG:
            edge_ok = False
        if edge_ok:
            return total
        half *= 2


def _expected_mutual_information(row_margins, col_margins, n):
    """Hypergeometric E[MI] under random partitions with fixed margins.

    Identical margin pairs are grouped (the contribution is symmetric in
    the two margins), and each pair is summed over the significant part
    of its hypergeometric support with a certified negligible tail.
    """
    pair_counts = {}
    for row_size in row_margins:
        for col_size in col_margins:
            key = (row_size, col_size) if row_size <= col_size else (col_size, row_size)
            pair_counts[key] = pair_counts.get(key, 0) + 1
    log_n = log(n)
    emi = 0.0
    pair_fn = _emi_pair_numpy if _np is not None else _emi_pair_scalar
    for (row_size, col_size), multiplicity in pair_counts.items():
        log_row_col = log(row_size * col_size)
        emi += multiplicity * pair_fn(row_size, col_size, n, log_n, log_row_col)
    return emi


def adjusted_mutual_information(contingency):
    """Adjusted Mutual Information from a :class:`SparseContingency`.

    Uses the arithmetic-mean normalizer, matching the reference
    definition.  Identical partitions score exactly 1.0.
    """
    n_rows = contingency.n_rows
    n_cols = contingency.n_cols
    # Identical partitions (up to label permutation): every cluster on
    # one side meets exactly one cluster on the other side.  This is a
    # perfect match -- never random agreement.
    if len(contingency.cells) == n_rows == n_cols:
        return 1.0
    # No split on either side: both partitions are trivial (possibly
    # empty).  They agree perfectly and must not be scored as random.
    if n_rows == n_cols and n_rows <= 1:
        return 1.0
    # Only one side is trivial: no shared information beyond chance.
    if n_rows == 1 or n_cols == 1:
        return 0.0

    n = contingency.n
    mi = _mutual_information(contingency)
    emi = _expected_mutual_information(
        contingency.row_margins, contingency.col_margins, n
    )
    normalizer = 0.5 * (
        _entropy(contingency.row_margins, n)
        + _entropy(contingency.col_margins, n)
    )
    denominator = normalizer - emi
    # Guard against 0.0 / 0.0 on a perfect match while preserving sign.
    if denominator < 0:
        denominator = min(denominator, -_EPS)
    else:
        denominator = max(denominator, _EPS)
    numerator = mi - emi
    if numerator < 0:
        numerator = min(numerator, -_EPS)
    else:
        numerator = max(numerator, _EPS)
    return numerator / denominator
