"""Independent reference paths used by tests and the acceptance harness."""

from __future__ import annotations

import math
from itertools import combinations

from .dataset import Dataset
from .engine import MergedStatistics, compute_permutation_statistic, make_spec
from .errors import InvalidParameterError


def exhaustive_two_group(
    dataset: Dataset,
    alternative: str = "two-sided",
    keep_distribution: bool = False,
) -> MergedStatistics:
    """Enumerate every fixed-size assignment for two groups.

    Index combinations are enumerated, not value combinations, so repeated
    observations remain separate assignments and receive the correct weight.
    The observed assignment is one member of the enumeration.
    """
    if dataset.n_groups != 2:
        raise InvalidParameterError("exhaustive reference supports exactly two groups")
    if alternative not in {"two-sided", "greater", "less"}:
        raise InvalidParameterError(f"unknown alternative {alternative!r}")

    values = dataset.values
    size_zero, size_one = dataset.sizes
    small_group = 0 if size_zero <= size_one else 1
    m = dataset.sizes[small_group]
    total = dataset.total_sum
    observed = dataset.observed_statistic
    observed_abs = abs(observed)

    merged = MergedStatistics()
    distribution: list[float] | None = [] if keep_distribution else None
    for chosen in combinations(range(len(values)), m):
        sum_small = math.fsum(values[index] for index in chosen)
        if dataset.statistic == "mean_difference":
            if small_group == 0:
                statistic = sum_small / size_zero - (total - sum_small) / size_one
            else:
                statistic = (total - sum_small) / size_zero - sum_small / size_one
        elif dataset.statistic == "sum_difference":
            if small_group == 0:
                statistic = sum_small - (total - sum_small)
            else:
                statistic = (total - sum_small) - sum_small
        else:
            raise InvalidParameterError(f"exhaustive reference does not support {dataset.statistic!r}")

        merged.evaluated += 1
        if statistic >= observed:
            merged.count_greater += 1
        if statistic <= observed:
            merged.count_less += 1
        if abs(statistic) >= observed_abs:
            merged.count_two_sided += 1
        if distribution is not None:
            distribution.append(statistic)

    if distribution is not None:
        merged.distribution = distribution
    return merged


def sequential_canonical_reference(
    dataset: Dataset,
    n_permutations: int,
    seed: int | str | bytes | bytearray,
    alternative: str = "two-sided",
    keep_distribution: bool = False,
) -> MergedStatistics:
    """Plain sequential reference over canonical indices ``0..B-1``.

    The production batching/merging path must be bit-for-bit equal to this
    loop.  It deliberately contains no shard planning or worker pool.
    """
    if n_permutations < 1:
        raise InvalidParameterError("n_permutations must be positive")
    spec = make_spec(dataset, seed, alternative, keep_distribution)
    merged = MergedStatistics()
    distribution: list[float] | None = [] if keep_distribution else None
    observed = spec.observed_statistic
    observed_abs = abs(observed)

    for index in range(n_permutations):
        statistic = compute_permutation_statistic(spec, index)
        merged.evaluated += 1
        if statistic >= observed:
            merged.count_greater += 1
        if statistic <= observed:
            merged.count_less += 1
        if abs(statistic) >= observed_abs:
            merged.count_two_sided += 1
        if distribution is not None:
            distribution.append(statistic)

    if distribution is not None:
        merged.distribution = distribution
    return merged
