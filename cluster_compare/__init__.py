"""cluster_compare: robust comparison of two cluster label assignments.

Public API
----------
compare(partition_a, partition_b) -> ComparisonResult
adjusted_rand_index(partition_a, partition_b) -> float
adjusted_mutual_information(partition_a, partition_b) -> float
contingency_table(partition_a, partition_b) -> SparseContingency

Each partition may be given as a positional sequence of labels, as a
mapping ``sample_id -> label``, or as a sequence of clusters (iterables
of sample ids).  See :mod:`cluster_compare._normalize` for the exact
input contract.
"""

from dataclasses import dataclass

from ._contingency import SparseContingency, build_contingency, has_numpy
from ._metrics import adjusted_rand_index as _ari_from
from ._metrics import adjusted_mutual_information as _ami_from
from ._normalize import (
    PartitionInputError,
    align_partitions,
    normalize_partition,
)

__all__ = [
    "ComparisonResult",
    "PartitionInputError",
    "SparseContingency",
    "adjusted_mutual_information",
    "adjusted_rand_index",
    "compare",
    "contingency_table",
    "has_numpy",
]

__version__ = "1.0.0"


@dataclass(frozen=True)
class ComparisonResult:
    """Outcome of comparing two partitions.

    ``dropped_a`` / ``dropped_b`` count samples that were excluded
    because their id was missing from the other partition (only possible
    for id-keyed inputs).
    """

    ari: float
    ami: float
    n_samples: int
    dropped_a: int
    dropped_b: int
    contingency: SparseContingency


def _prepare(partition_a, partition_b):
    part_a = normalize_partition(partition_a, name="partition_a")
    part_b = normalize_partition(partition_b, name="partition_b")
    labels_a, labels_b, dropped_a, dropped_b = align_partitions(part_a, part_b)
    contingency = build_contingency(labels_a, labels_b)
    return contingency, dropped_a, dropped_b


def compare(partition_a, partition_b):
    """Compare two partitions and return a :class:`ComparisonResult`."""
    contingency, dropped_a, dropped_b = _prepare(partition_a, partition_b)
    return ComparisonResult(
        ari=_ari_from(contingency),
        ami=_ami_from(contingency),
        n_samples=contingency.n,
        dropped_a=dropped_a,
        dropped_b=dropped_b,
        contingency=contingency,
    )


def adjusted_rand_index(partition_a, partition_b):
    """Adjusted Rand Index between two partitions (exact pair counts)."""
    contingency, _, _ = _prepare(partition_a, partition_b)
    return _ari_from(contingency)


def adjusted_mutual_information(partition_a, partition_b):
    """Adjusted Mutual Information between two partitions (nats)."""
    contingency, _, _ = _prepare(partition_a, partition_b)
    return _ami_from(contingency)


def contingency_table(partition_a, partition_b):
    """Sparse contingency table of two partitions (non-empty cells only)."""
    contingency, _, _ = _prepare(partition_a, partition_b)
    return contingency
