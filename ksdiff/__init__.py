"""Exact, chunk-safe two-sample distribution difference (KS) component."""

from .api import (
    KSDiffer,
    ks_diff,
    ks_diff_chunks,
    ks_two_sample,
)
from .engine import evaluate_prepared
from .native import load_native, native_available
from .normalize import SeriesBuilder, is_missing_value, prepare_series
from .types import KSDiffResult

__version__ = "1.0.0"

__all__ = [
    "KSDiffResult",
    "KSDiffer",
    "SeriesBuilder",
    "evaluate_prepared",
    "is_missing_value",
    "ks_diff",
    "ks_diff_chunks",
    "ks_two_sample",
    "load_native",
    "native_available",
    "prepare_series",
    "__version__",
]
