"""emdstats — deterministic 1-D earth mover's distance statistics.

A zero-third-party-dependency tool for two empirical distributions with
sharded ingestion, empty distributions, duplicate values, deterministic
order-independent merges and continuous updates.  The summary is an exact
sorted weighted support (memory <= support points); an optional C kernel
accelerates merges while a pure-Python reference kernel remains the fallback.

Quick start::

    from emdstats import emd, Distribution, EMDStats

    result = emd([0, 1, 1, 2], [0.5, 1.5, 2.5])
    print(result)          # normalized Wasserstein-1, a float

    tracker = EMDStats()
    tracker.add_a([0, 1, 2])
    tracker.add_b([1, 2, 3])
    print(tracker.distance())

See ``README.md`` and ``acceptance.py`` for the full contract and gates.
"""

from __future__ import annotations

from ._engine import (
    EMDStatus,
    aggregate,
    merge_sorted,
    weighted_quantile,
    w1_sweep,
)
from ._model import (
    EMDResult,
    EMDStats,
    EMDTracker,
    EMDCounter,
    Distribution,
    DistSummary,
    Summary,
    ShardConfig,
    ShardSpec,
    earth_mover_distance,
    emd,
    exact_emd,
    merge_all,
    merge_distributions,
    sharded_emd,
    partition_shards,
    split_shards,
    iter_shards,
    shard_range,
    wasserstein_distance,
)
from ._native import engine_name, native_available

__version__ = "1.0.0"

__all__ = [
    "__version__",
    # Core distance API
    "emd",
    "exact_emd",
    "earth_mover_distance",
    "wasserstein_distance",
    "EMDResult",
    "EMDStatus",
    # Summaries and trackers
    "Distribution",
    "DistSummary",
    "Summary",
    "EMDStats",
    "EMDTracker",
    "EMDCounter",
    # Sharding and merging
    "ShardConfig",
    "ShardSpec",
    "shard_range",
    "partition_shards",
    "split_shards",
    "iter_shards",
    "merge_all",
    "merge_distributions",
    "sharded_emd",
    # Lower-level kernels
    "aggregate",
    "merge_sorted",
    "w1_sweep",
    "weighted_quantile",
    # Backend info
    "engine_name",
    "native_available",
]
