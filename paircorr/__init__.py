"""paircorr — pairwise-missing correlation matrix statistics.

A zero-runtime-dependency Python package (standard library only) with an
optional C++/long-double acceleration core loaded via ``ctypes``.  The
public API is stable and backend-neutral:

>>> from paircorr import CorrelationAccumulator
>>> acc = CorrelationAccumulator(["a", "b"])
>>> acc.update([1.0, 2.0])
>>> acc.update([None, 3.0])
>>> rep = acc.report()
>>> rep.counts
[[2, 1], [1, 2]]
>>> rep.status[0][1]
'ok'

Pairwise deletion is used everywhere: a variable pair contributes a row
iff both cells are observed.  Missing values are never filled with zero.
"""

from __future__ import annotations

from .core import (
    CorrelationAccumulator,
    CorrelationReport,
    MatrixResult,
    PairResult,
    STATUS_LABELS,
    compute_correlation_matrix,
    merge_accumulators,
    split_shards,
)
from .native import backend_name, native_available
from .workers import run_shards, run_shards_acc

__version__ = "1.0.0"
__all__ = [
    "CorrelationAccumulator",
    "CorrelationMatrix",
    "CorrelationReport",
    "MatrixResult",
    "PairResult",
    "STATUS_LABELS",
    "backend_name",
    "compute_correlation_matrix",
    "merge_accumulators",
    "native_available",
    "run_shards",
    "run_shards_acc",
    "split_shards",
    "__version__",
]

# Descriptive alias: the accumulator *is* the matrix statistics builder.
CorrelationMatrix = CorrelationAccumulator
