"""Reproducible two-group permutation testing with sharded execution.

The package uses only the Python standard library.  Every random permutation
is addressed by its canonical zero-based index, so the result does not depend
on the number of worker processes, shard boundaries, or completion order.
"""

from .dataset import Dataset, parse_groups
from .early import EarlyStopConfig
from .engine import (
    MergedStatistics,
    PermutationTest,
    PermutationTester,
    ShardStatistics,
    merge_shards,
    perm_test,
    permutation_test,
    permutation_pvalue,
    run_permutation_test,
    run_sharded,
)
from .errors import (
    EmptyGroupError,
    InvalidParameterError,
    PermutationTestError,
    QuantileError,
)
from .interval import (
    ConfidenceInterval,
    clopper_pearson_interval,
    regularized_beta_cdf,
    wilson_interval,
)
from .quantile import quantile, quantile_95
from .result import PermutationResult

__version__ = "1.0.0"

__all__ = [
    "Dataset",
    "EarlyStopConfig",
    "EmptyGroupError",
    "InvalidParameterError",
    "MergedStatistics",
    "PermutationResult",
    "PermutationTest",
    "PermutationTestError",
    "PermutationTester",
    "QuantileError",
    "ShardStatistics",
    "ConfidenceInterval",
    "clopper_pearson_interval",
    "regularized_beta_cdf",
    "merge_shards",
    "parse_groups",
    "perm_test",
    "permutation_test",
    "permutation_pvalue",
    "quantile",
    "quantile_95",
    "run_permutation_test",
    "run_sharded",
    "wilson_interval",
]
