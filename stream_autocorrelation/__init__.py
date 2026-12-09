"""Streaming autocorrelation and dominant-period estimation.

The package is intentionally standard-library-only at runtime.  A small C
kernel is used automatically when its prebuilt/shared source is available;
every numeric path has a deterministic pure-Python implementation.
"""

from __future__ import annotations

from .estimator import (
    EstimatorConfig,
    StreamingPeriodEstimator,
    batch_autocorrelation,
    batch_estimate,
    peak_at_lag,
)
from .engine import StreamingAutocorrelator
from .kernel import correlation_curve
from .native_backend import backend_name, build_native, native_available
from .peaks import select_period
from .types import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_UNKNOWN,
    PeakInfo,
    PeriodEstimate,
)

__version__ = "1.0.0"

__all__ = [
    "StreamingPeriodEstimator",
    "StreamingAutocorrelator",
    "EstimatorConfig",
    "PeriodEstimate",
    "PeakInfo",
    "batch_estimate",
    "batch_autocorrelation",
    "correlation_curve",
    "select_period",
    "peak_at_lag",
    "native_available",
    "build_native",
    "backend_name",
    "CONFIDENCE_UNKNOWN",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "CONFIDENCE_HIGH",
    "__version__",
]
