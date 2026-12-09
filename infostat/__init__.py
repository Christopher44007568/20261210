"""infostat — high-accuracy entropy and mutual-information statistics.

A zero-dependency Python library for estimating Shannon entropy and mutual
information from many shards of streaming ``(x, y)`` observations.  It handles
zero probabilities, rare categories, missing items and continuous updates,
merges shards in any order, and publishes immutable snapshots.

Quick start::

    from infostat import InformationStats, merge_shards

    stats = InformationStats()
    for x, y in records:
        stats.update(x, y)
    report = stats.report()
    print(report.entropy_joint, report.mutual_information)

    shards = [InformationStats() for _ in range(4)]
    ...
    merged = merge_shards(shards)   # order-independent exact count merge
    snapshot = merged.snapshot()    # immutable published view
"""

from __future__ import annotations

from .core import (
    MISSING,
    MissingSentinel,
    InformationStats,
    Shard,
    merge_counts,
    merge_shards,
    pair_counts,
)
from .mathcore import (
    base_divisor,
    conditional_breakdown,
    entropy_from_counts,
    log_count,
    log_ratio,
)
from .reference import (
    compare_report_to_decimal,
    decimal_metrics,
    max_abs_error,
)
from .snapshot import MetricReport, MissingInfo, Snapshot, format_label

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "InformationStats",
    "Shard",
    "Snapshot",
    "MetricReport",
    "MissingInfo",
    "MISSING",
    "MissingSentinel",
    "merge_shards",
    "merge_counts",
    "pair_counts",
    "entropy_from_counts",
    "conditional_breakdown",
    "log_ratio",
    "log_count",
    "base_divisor",
    "decimal_metrics",
    "compare_report_to_decimal",
    "max_abs_error",
    "format_label",
]
