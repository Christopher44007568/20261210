"""Weighted leave-one-out residual anomaly statistics, pure Python."""

from .detector import (
    LeaveOneOutResidualDetector,
    analyze_rows,
    compute_loo_residuals,
    nearest_rank_quantile,
)
from .model import AnomalyReport, FeatureResult, RowResult
from .parsing import Sample, normalize_samples
from .reference import recompute_loo_reference, reference_loo_feature
from .stats import WeightedLOOAccumulator

__version__ = "1.0.0"

LeaveOneOutResidualAnomalyDetector = LeaveOneOutResidualDetector
LOOResidualAnalyzer = LeaveOneOutResidualDetector
LOOResidualStatistics = WeightedLOOAccumulator
detect_loo_anomalies = analyze_rows

__all__ = [
    "AnomalyReport",
    "FeatureResult",
    "LeaveOneOutResidualDetector",
    "RowResult",
    "Sample",
    "WeightedLOOAccumulator",
    "__version__",
    "analyze_rows",
    "LeaveOneOutResidualAnomalyDetector",
    "LOOResidualAnalyzer",
    "LOOResidualStatistics",
    "detect_loo_anomalies",
    "compute_loo_residuals",
    "nearest_rank_quantile",
    "normalize_samples",
    "recompute_loo_reference",
    "reference_loo_feature",
]
