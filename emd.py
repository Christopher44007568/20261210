"""Root-level convenience shim so ``import emd`` works from the repo root.

The canonical package is :mod:`emdstats`; this module simply re-exports its
public API.  Prefer ``import emdstats`` in code and documentation.
"""

from emdstats import *  # noqa: F401,F403
from emdstats import (  # noqa: F401
    Distribution,
    EMDResult,
    EMDStats,
    EMDTracker,
    __version__,
    earth_mover_distance,
    emd,
    engine_name,
    exact_emd,
    merge_all,
    native_available,
    partition_shards,
    sharded_emd,
    wasserstein_distance,
)

__all__ = [
    "emd", "exact_emd", "earth_mover_distance", "wasserstein_distance",
    "EMDResult", "Distribution", "EMDStats", "EMDTracker",
    "merge_all", "sharded_emd", "partition_shards", "engine_name", "native_available",
    "__version__",
]
