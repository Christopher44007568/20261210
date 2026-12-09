"""O(number of features) weighted sufficient statistics and LOO algebra."""

from __future__ import annotations

import math
import sys
from typing import Any, Sequence

from .model import FeatureResult
from .parsing import Sample, parse_weight


class WeightedLOOAccumulator:
    """Incremental weighted Welford state for each feature.

    The persistent state contains only per-feature arrays.  Rows are never
    stored by the accumulator.  A minimum-value coordinate origin is kept per
    feature so translations do not cause unnecessary cancellation.
    """

    def __init__(self, feature_names: Sequence[str]):
        self.feature_names = [str(name) for name in feature_names]
        self.dimension = len(self.feature_names)
        self.weight_sum = [0.0] * self.dimension
        self.mean = [0.0] * self.dimension
        self.m2 = [0.0] * self.dimension
        self.origin: list[float | None] = [None] * self.dimension
        self.present_count = [0] * self.dimension
        self.sample_count = 0

    def add_sample(self, values: Sequence[float | None], weight: Any = 1.0) -> None:
        if len(values) != self.dimension:
            raise ValueError(
                f"expected {self.dimension} features, got {len(values)}"
            )
        sample_weight = parse_weight(weight)
        self.sample_count += 1

        for index, raw_value in enumerate(values):
            if raw_value is None:
                continue
            value = float(raw_value)
            if not math.isfinite(value):
                raise ValueError("feature values must be finite or missing")

            self.present_count[index] += 1
            old_origin = self.origin[index]
            if old_origin is None:
                self.origin[index] = value
                shifted = 0.0
            elif value < old_origin:
                shift = old_origin - value
                self.mean[index] += shift
                self.origin[index] = value
                shifted = 0.0
            else:
                shifted = value - old_origin

            if sample_weight == 0.0:
                continue

            total_weight = self.weight_sum[index]
            new_total = total_weight + sample_weight
            delta = shifted - self.mean[index]
            new_mean = self.mean[index] + (sample_weight / new_total) * delta
            delta_new = shifted - new_mean
            self.m2[index] += sample_weight * delta * delta_new
            self.mean[index] = new_mean
            self.weight_sum[index] = new_total

    def state_size_bytes(self) -> int:
        """Estimate retained Python object bytes for the O(D) state."""

        total = 0
        arrays = (
            self.weight_sum,
            self.mean,
            self.m2,
            self.origin,
            self.present_count,
        )
        for array in arrays:
            total += sys.getsizeof(array)
            for item in array:
                total += sys.getsizeof(item)
        total += sys.getsizeof(self.feature_names)
        for name in self.feature_names:
            total += sys.getsizeof(name)
        total += sys.getsizeof(self.sample_count)
        return total

    def export_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "feature_names": list(self.feature_names),
            "weight_sum": list(self.weight_sum),
            "mean": list(self.mean),
            "m2": list(self.m2),
            "origin": list(self.origin),
            "present_count": list(self.present_count),
            "sample_count": self.sample_count,
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "WeightedLOOAccumulator":
        names = list(state["feature_names"])
        accumulator = cls(names)
        arrays = (
            "weight_sum",
            "mean",
            "m2",
            "origin",
            "present_count",
        )
        expected = len(names)
        for name in arrays:
            values = state[name]
            if len(values) != expected:
                raise ValueError(f"state array {name!r} has wrong length")
            setattr(accumulator, name, list(values))
        accumulator.sample_count = int(state.get("sample_count", 0))
        return accumulator

    def global_scale(self, index: int) -> float:
        total_weight = self.weight_sum[index]
        if total_weight <= 0.0:
            return 0.0
        variance = max(0.0, self.m2[index] / total_weight)
        return math.sqrt(variance)

    def loo_feature(
        self,
        index: int,
        value: float | None,
        weight: float,
        *,
        included: bool = True,
    ) -> FeatureResult:
        """Compute exact LOO statistics.

        For ``included=True`` the target occurrence is already part of this
        accumulator and its weighted contribution is subtracted.  For
        ``included=False`` the current state is the leave-one-out set.
        """

        name = self.feature_names[index]
        sample_weight = parse_weight(weight)
        if value is None:
            return FeatureResult(
                name=name,
                value=None,
                present=False,
                supported=False,
                weight=sample_weight,
                note="missing feature value",
            )

        total_weight = self.weight_sum[index]
        global_scale = self.global_scale(index)
        result = FeatureResult(
            name=name,
            value=float(value),
            present=True,
            supported=False,
            weight=sample_weight,
            total_weight=total_weight,
            global_scale=global_scale,
        )

        origin = self.origin[index]
        shifted_value = float(value) if origin is None else float(value) - origin

        if not included:
            leave_weight = total_weight
            if leave_weight <= 0.0:
                result.note = "no weighted observations in leave-one-out set"
                return result
            loo_mean_shifted = self.mean[index]
            residual = shifted_value - loo_mean_shifted
            m2_loo = max(0.0, self.m2[index])
        else:
            leave_weight = total_weight - sample_weight
            rounding_tolerance = 1e-12 * max(1.0, abs(total_weight), abs(sample_weight))
            if leave_weight < 0.0 and leave_weight > -rounding_tolerance:
                leave_weight = 0.0
            if leave_weight <= 0.0:
                result.leave_out_weight = 0.0
                result.note = "leave-one-out set has no positive weight"
                return result

            if total_weight <= 0.0:
                result.note = "accumulator has no positive total weight"
                return result

            global_mean_shifted = self.mean[index]
            global_deviation = shifted_value - global_mean_shifted
            residual = global_deviation * total_weight / leave_weight
            correction = (
                leave_weight
                * sample_weight
                / total_weight
                * residual
                * residual
            )
            m2_loo_raw = self.m2[index] - correction
            roundoff_bound = (
                64.0
                * sys.float_info.epsilon
                * max(abs(self.m2[index]), abs(correction), abs(m2_loo_raw))
            )
            if m2_loo_raw < roundoff_bound:
                # The leave-one-out centered sum is zero (or numerically
                # indistinguishable from zero after the subtraction).
                m2_loo = 0.0
            else:
                m2_loo = max(0.0, m2_loo_raw)

        loo_mean = float(value) - residual
        loo_variance = m2_loo / leave_weight
        loo_scale = math.sqrt(max(0.0, loo_variance))
        constant_exclusion = loo_variance == 0.0 and residual != 0.0

        if loo_scale > 0.0:
            z_score = abs(residual) / loo_scale
        elif constant_exclusion:
            z_score = math.inf
        else:
            z_score = 0.0

        result.supported = True
        result.leave_out_weight = leave_weight
        result.loo_mean = loo_mean
        result.residual = residual
        result.loo_variance = loo_variance
        result.loo_scale = loo_scale
        result.z_score = z_score
        result.score = z_score
        result.constant_exclusion = constant_exclusion
        if constant_exclusion:
            result.note = "leave-one-out column is constant"
        return result


def accumulator_for_samples(samples: Sequence[Sample], feature_names: Sequence[str]) -> WeightedLOOAccumulator:
    accumulator = WeightedLOOAccumulator(feature_names)
    for sample in samples:
        accumulator.add_sample(sample.values, sample.weight)
    return accumulator
