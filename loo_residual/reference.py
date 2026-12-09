"""Slow, obviously correct recomputation oracle used by tests and benchmark."""

from __future__ import annotations

import math
from typing import Any

from .parsing import Sample


def reference_loo_feature(
    samples: Sequence[Sample], index: int, feature_index: int
) -> dict[str, Any]:
    """Recompute the weighted LOO statistic for one occurrence/feature.

    Every other sample occurrence is visited explicitly.  Identical rows are
    therefore separate contributions and removing ``index`` removes exactly
    that occurrence's weight.
    """

    target = samples[index]
    value = target.values[feature_index]
    if value is None:
        return {
            "present": False,
            "supported": False,
            "value": None,
            "loo_mean": None,
            "residual": None,
            "loo_variance": None,
            "loo_scale": None,
            "z_score": None,
        }

    others: list[tuple[float, float]] = []
    for other_index, sample in enumerate(samples):
        if other_index == index:
            continue
        other_value = sample.values[feature_index]
        if other_value is not None:
            others.append((other_value, sample.weight))

    leave_weight = math.fsum(weight for _, weight in others)
    if leave_weight <= 0.0:
        return {
            "present": True,
            "supported": False,
            "value": value,
            "leave_out_weight": leave_weight,
            "loo_mean": None,
            "residual": None,
            "loo_variance": None,
            "loo_scale": None,
            "z_score": None,
        }

    loo_mean = math.fsum(value_weight * weight for value_weight, weight in others) / leave_weight
    residual = value - loo_mean
    loo_variance = math.fsum(
        weight * (other_value - loo_mean) ** 2 for other_value, weight in others
    ) / leave_weight
    loo_variance = max(0.0, loo_variance)
    loo_scale = math.sqrt(loo_variance)
    if loo_scale > 0.0:
        z_score = abs(residual) / loo_scale
    elif residual != 0.0:
        z_score = math.inf
    else:
        z_score = 0.0

    return {
        "present": True,
        "supported": True,
        "value": value,
        "leave_out_weight": leave_weight,
        "loo_mean": loo_mean,
        "residual": residual,
        "loo_variance": loo_variance,
        "loo_scale": loo_scale,
        "z_score": z_score,
    }


def recompute_loo_reference(samples: Sequence[Sample]) -> list[list[dict[str, Any]]]:
    return [
        [reference_loo_feature(samples, index, feature_index)
         for feature_index in range(len(samples[0].values))]
        for index in range(len(samples))
    ]
