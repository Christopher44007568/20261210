"""Input normalization and deterministic two/multi-group datasets."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import EmptyGroupError, InvalidParameterError

Number = int | float


def as_finite_float(value: Any, where: str) -> float:
    """Convert one numeric observation to float64 and reject non-finite values."""
    if isinstance(value, bool):
        result = float(value)
    elif isinstance(value, (int, float)):
        result = float(value)
    else:
        raise InvalidParameterError(f"{where} contains non-numeric value {value!r} ({type(value).__name__})")
    if not math.isfinite(result):
        raise InvalidParameterError(f"{where} contains NaN or infinity; permutation inputs must be finite")
    return result


def _group_name(value: Any, index: int) -> str:
    if value is None:
        return "<None>"
    if isinstance(value, str):
        return value
    return str(value)


@dataclass(frozen=True)
class Dataset:
    """Normalized grouped observations.

    ``values`` is the pooled sequence in group order.  ``offsets`` and
    ``sizes`` describe each contiguous group in that pooled sequence.
    """

    names: tuple[str, ...]
    groups: tuple[tuple[float, ...], ...]
    sizes: tuple[int, ...]
    values: tuple[float, ...]
    offsets: tuple[int, ...]
    total_sum: float
    statistic: str
    observed_statistic: float

    @property
    def n_groups(self) -> int:
        return len(self.groups)

    @property
    def n_samples(self) -> int:
        return len(self.values)

    def group_indices(self, group_index: int) -> range:
        start = self.offsets[group_index]
        return range(start, start + self.sizes[group_index])


def _validate_statistic(statistic: str | None, n_groups: int) -> str:
    if statistic is None:
        if n_groups == 2:
            return "mean_difference"
        return "mean_range"
    allowed_two = {"mean_difference", "sum_difference"}
    allowed_multi = {"mean_range"}
    if n_groups == 2 and statistic in allowed_two | allowed_multi:
        return statistic
    if n_groups > 2 and statistic in allowed_multi:
        return statistic
    if n_groups == 2:
        raise InvalidParameterError(
            f"statistic={statistic!r} is not supported for two groups; expected one of {sorted(allowed_two | allowed_multi)}"
        )
    raise InvalidParameterError(f"statistic={statistic!r} is not supported for {n_groups} groups; expected 'mean_range'")


def _observed_statistic(groups: tuple[tuple[float, ...], ...], statistic: str) -> float:
    sums = tuple(math.fsum(group) for group in groups)
    means = tuple(total / len(group) for total, group in zip(sums, groups, strict=True))
    if statistic == "mean_difference":
        return means[0] - means[1]
    if statistic == "sum_difference":
        return sums[0] - sums[1]
    if statistic == "mean_range":
        return max(means) - min(means)
    raise InvalidParameterError(f"unknown statistic {statistic!r}")


def make_dataset(
    group_values: Sequence[Sequence[Number]],
    group_names: Sequence[Any] | None = None,
    statistic: str | None = None,
) -> Dataset:
    """Build and validate a dataset from an ordered sequence of group samples."""
    raw_groups = list(group_values)
    if len(raw_groups) < 2:
        raise InvalidParameterError("permutation testing requires at least two groups")

    names: list[str] = []
    groups: list[tuple[float, ...]] = []
    for index, raw_group in enumerate(raw_groups):
        name = _group_name(group_names[index] if group_names is not None else f"group_{index}", index)
        try:
            converted = tuple(as_finite_float(value, f"group {name!r}") for value in raw_group)
        except TypeError as exc:
            raise InvalidParameterError(f"group {name!r} must be a sequence of numbers") from exc
        if len(converted) == 0:
            raise EmptyGroupError(name, index)
        names.append(name)
        groups.append(converted)

    sizes = tuple(len(group) for group in groups)
    values = tuple(value for group in groups for value in group)
    offsets: list[int] = []
    running = 0
    for size in sizes:
        offsets.append(running)
        running += size
    chosen = _validate_statistic(statistic, len(groups))
    observed = _observed_statistic(groups, chosen)
    return Dataset(
        names=tuple(names),
        groups=tuple(groups),
        sizes=sizes,
        values=values,
        offsets=tuple(offsets),
        total_sum=math.fsum(values),
        statistic=chosen,
        observed_statistic=observed,
    )


def parse_groups(
    groups: Mapping[Any, Sequence[Number]] | Sequence[Sequence[Number]] | None = None,
    values: Sequence[Number] | None = None,
    labels: Sequence[Any] | None = None,
    *,
    group_order: Sequence[Any] | None = None,
    statistic: str | None = None,
) -> Dataset:
    """Parse mapping, ordered group sequences, or long ``(values, labels)`` input.

    Examples
    --------
    ``parse_groups({"control": [1, 2], "treatment": [3, 4]})``
    ``parse_groups([[1, 2], [3, 4]])``
    ``parse_groups(values=[1, 2, 3], labels=["a", "a", "b"])``
    """
    if values is not None or labels is not None:
        if values is None or labels is None:
            raise InvalidParameterError("long-format input requires both values and labels")
        if len(values) != len(labels):
            raise InvalidParameterError(
                f"values and labels have different lengths: {len(values)} != {len(labels)}"
            )
        grouped: dict[Any, list[float]] = {}
        for label, value in zip(labels, values, strict=True):
            if label not in grouped:
                grouped[label] = []
            grouped[label].append(as_finite_float(value, f"value for label {label!r}"))
        if group_order is not None:
            order = list(group_order)
            order_set = set(order)
            extra = [label for label in grouped if label not in order_set]
            if extra:
                raise InvalidParameterError(f"labels contain groups not declared in group_order: {extra}")
            group_values = [grouped.get(label, []) for label in order]
        else:
            order = list(grouped.keys())
            group_values = [grouped[label] for label in order]
        return make_dataset(group_values, group_names=order, statistic=statistic)

    if groups is None:
        raise InvalidParameterError("provide groups as a mapping/sequence or provide values and labels")

    if isinstance(groups, Mapping):
        names = list(groups.keys())
        return make_dataset([groups[name] for name in names], group_names=names, statistic=statistic)

    if isinstance(groups, (str, bytes, bytearray)) or not isinstance(groups, Sequence):
        raise InvalidParameterError(
            "groups must be a mapping of name -> values or a sequence of group value sequences"
        )

    if len(groups) == 0:
        raise EmptyGroupError("<all groups>", None)

    first = groups[0]
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        # A flat numeric sequence is not a group collection.  The common
        # two-sample positional API is handled by PermutationTester.from_two_samples.
        raise InvalidParameterError(
            "a flat numeric sequence cannot be interpreted as groups; use values=/labels= or from_two_samples(x, y)"
        )
    return make_dataset(groups, statistic=statistic)


def coerce_two_samples(first: Sequence[Number], second: Sequence[Number]) -> Dataset:
    """Build a two-group dataset from ``x`` and ``y`` sample sequences."""
    return make_dataset([first, second], group_names=("group_0", "group_1"), statistic="mean_difference")
