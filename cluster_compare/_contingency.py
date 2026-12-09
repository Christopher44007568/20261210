"""Sparse contingency table over two aligned label sequences.

Only non-empty (cluster_a, cluster_b) combinations are stored, so memory
grows with the number of observed combinations, not with the product of
the number of clusters.  Counts are exact Python integers.
"""

from collections import Counter

from ._normalize import PartitionInputError

try:
    import numpy as _np
except ImportError:  # pragma: no cover - depends on environment
    _np = None


def has_numpy():
    return _np is not None


class SparseContingency:
    """Sparse cross-tabulation of two partitions of the same samples.

    Attributes
    ----------
    cells : dict
        ``(row_code, col_code) -> count`` for every non-empty combination.
    row_margins, col_margins : list of int
        Cluster sizes per side; only non-empty clusters appear.
    row_labels, col_labels : list
        Original labels corresponding to each code.
    n : int
        Total number of counted samples.
    """

    __slots__ = (
        "cells",
        "row_margins",
        "col_margins",
        "row_labels",
        "col_labels",
        "n",
    )

    def __init__(self, cells, row_margins, col_margins, row_labels, col_labels, n):
        self.cells = cells
        self.row_margins = row_margins
        self.col_margins = col_margins
        self.row_labels = row_labels
        self.col_labels = col_labels
        self.n = n

    @property
    def n_rows(self):
        return len(self.row_labels)

    @property
    def n_cols(self):
        return len(self.col_labels)


def _factorize(labels):
    try:
        uniques = list(dict.fromkeys(labels))
    except TypeError as exc:
        raise PartitionInputError(
            "labels must be hashable; mixing cluster collections and plain "
            "labels is not allowed"
        ) from exc
    codes = {label: code for code, label in enumerate(uniques)}
    return uniques, codes


def build_contingency(labels_a, labels_b):
    """Build the sparse contingency table for two parallel label lists."""
    if len(labels_a) != len(labels_b):
        raise ValueError("label sequences must be aligned and equally long")
    row_labels, row_codes = _factorize(labels_a)
    col_labels, col_codes = _factorize(labels_b)
    n_cols = len(col_labels)
    n = len(labels_a)

    if n == 0:
        cells = {}
    elif _np is not None:
        cells = _cells_numpy(labels_a, labels_b, row_codes, col_codes, n_cols)
    else:
        cells = _cells_pure(labels_a, labels_b, row_codes, col_codes)

    row_margins = [0] * len(row_labels)
    col_margins = [0] * n_cols
    for (row, col), count in cells.items():
        row_margins[row] += count
        col_margins[col] += count

    # Count-verification pass: every sample must be accounted for exactly
    # once, and margins must be consistent with the cells.
    if sum(cells.values()) != n:
        raise AssertionError("contingency cells do not sum to the sample count")
    if sum(row_margins) != n or sum(col_margins) != n:
        raise AssertionError("contingency margins do not sum to the sample count")

    return SparseContingency(
        cells, row_margins, col_margins, row_labels, col_labels, n
    )


def _cells_pure(labels_a, labels_b, row_codes, col_codes):
    get_row = row_codes.__getitem__
    get_col = col_codes.__getitem__
    coded_a = list(map(get_row, labels_a))
    coded_b = list(map(get_col, labels_b))
    return dict(Counter(zip(coded_a, coded_b)))


def _cells_numpy(labels_a, labels_b, row_codes, col_codes, n_cols):
    get_row = row_codes.__getitem__
    get_col = col_codes.__getitem__
    coded_a = _np.fromiter(map(get_row, labels_a), dtype=_np.int64, count=len(labels_a))
    coded_b = _np.fromiter(map(get_col, labels_b), dtype=_np.int64, count=len(labels_b))
    combined = coded_a * n_cols + coded_b
    uniq, counts = _np.unique(combined, return_counts=True)
    cells = {}
    for key, count in zip(uniq.tolist(), counts.tolist()):
        cells[(key // n_cols, key % n_cols)] = count
    return cells
