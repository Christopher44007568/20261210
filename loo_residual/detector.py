"""Public leave-one-out residual anomaly detector."""

from __future__ import annotations

import math
from typing import Any, Sequence

from .model import AnomalyReport, FeatureResult, RowResult
from .parsing import Sample, normalize_samples, parse_weight
from .stats import WeightedLOOAccumulator


AGGREGATIONS = ("max", "rms", "mean")
ZERO_SCALE_POLICIES = ("infinite", "global_floor", "zero")


def nearest_rank_quantile(values: Sequence[float], quantile: float) -> float:
    if not 0.0 <= quantile <= 1.0:
        raise ValueError("quantile must be in [0, 1]")
    if not values:
        raise ValueError("cannot compute quantile of empty sequence")
    ordered = sorted(values)
    rank = max(1, math.ceil(quantile * len(ordered)))
    return ordered[rank - 1]


class LeaveOneOutResidualDetector:
    """Weighted, missing-aware leave-one-out residual anomaly detector.

    The detector maintains O(F) sufficient statistics.  ``evaluate`` subtracts
    each occurrence's own contribution from those statistics, so every LOO
    result is the same as explicitly recomputing over all other occurrences.
    """

    def __init__(
        self,
        feature_names: Sequence[str] | None = None,
        threshold: float = 3.0,
        aggregation: str = "max",
        zero_scale_policy: str = "infinite",
        regularization_floor: float = 0.0,
        alert_quantile: float | None = None,
    ):
        if threshold < 0.0:
            raise ValueError("threshold must be non-negative")
        if aggregation not in AGGREGATIONS:
            raise ValueError(f"aggregation must be one of {AGGREGATIONS}")
        if zero_scale_policy not in ZERO_SCALE_POLICIES:
            raise ValueError(f"zero_scale_policy must be one of {ZERO_SCALE_POLICIES}")
        if regularization_floor < 0.0:
            raise ValueError("regularization_floor must be non-negative")
        if alert_quantile is not None and not 0.0 <= alert_quantile <= 1.0:
            raise ValueError("alert_quantile must be in [0, 1]")

        self.feature_names: list[str] | None = (
            [str(name) for name in feature_names] if feature_names is not None else None
        )
        self.threshold = float(threshold)
        self.aggregation = aggregation
        self.zero_scale_policy = zero_scale_policy
        self.regularization_floor = float(regularization_floor)
        self.alert_quantile = alert_quantile
        self.accumulator: WeightedLOOAccumulator | None = None

    def _ensure_accumulator(self, names: Sequence[str]) -> WeightedLOOAccumulator:
        if self.accumulator is None:
            self.feature_names = [str(name) for name in names]
            self.accumulator = WeightedLOOAccumulator(self.feature_names)
        elif self.accumulator.dimension != len(names):
            raise ValueError(
                f"feature count changed from {self.accumulator.dimension} to {len(names)}"
            )
        return self.accumulator

    def fit(
        self,
        rows: Any,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
    ) -> "LeaveOneOutResidualDetector":
        names, samples = normalize_samples(
            rows, self.feature_names, weights=weights, ids=ids
        )
        accumulator = self._ensure_accumulator(names)
        for sample in samples:
            accumulator.add_sample(sample.values, sample.weight)
        return self

    def update(self, row: Any, weight: Any = None) -> "LeaveOneOutResidualDetector":
        """Add one normalized numeric row or one flexible mapping row."""

        if isinstance(row, Sample):
            accumulator = self._ensure_accumulator(row.values)
            accumulator.add_sample(row.values, row.weight if weight is None else weight)
            return self

        if isinstance(row, dict):
            _, samples = normalize_samples([row], self.feature_names)
            sample = samples[0]
            accumulator = self._ensure_accumulator(sample.values)
            accumulator.add_sample(
                sample.values, sample.weight if weight is None else parse_weight(weight)
            )
            return self

        if isinstance(row, (list, tuple)):
            values = tuple(parse_number_fast(value) for value in row)
            accumulator = self._ensure_accumulator(values)
            accumulator.add_sample(values, 1.0 if weight is None else weight)
            return self

        raise TypeError("update expects a sequence row, mapping row, or Sample")

    def update_many(
        self,
        rows: Any,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
    ) -> "LeaveOneOutResidualDetector":
        return self.fit(rows, weights=weights, ids=ids)

    def update_and_score(
        self,
        row: Any,
        weight: Any = None,
        sample_id: str | None = None,
    ) -> RowResult:
        """Add one sample and score it against all previously seen samples.

        This is the causal streaming API.  The batch :meth:`evaluate` path
        uses the complete accumulated set and subtracts each occurrence from
        the final sufficient statistics; that is the order-independent
        contract used by reordering tests.
        """

        if isinstance(row, Sample):
            values = row.values
            sample_weight = row.weight if weight is None else parse_weight(weight)
            uid = row.uid if sample_id is None else str(sample_id)
        elif isinstance(row, dict):
            _, samples = normalize_samples([row], self.feature_names)
            sample = samples[0]
            values = sample.values
            sample_weight = sample.weight if weight is None else parse_weight(weight)
            uid = sample.uid if sample_id is None else str(sample_id)
        elif isinstance(row, (list, tuple)):
            values = tuple(parse_number_fast(value) for value in row)
            sample_weight = 1.0 if weight is None else parse_weight(weight)
        else:
            raise TypeError("update_and_score expects a sequence row, mapping row, or Sample")

        accumulator = self._ensure_accumulator(values)
        if sample_id is not None:
            uid = str(sample_id)
        else:
            uid = f"row-{accumulator.sample_count:06d}"
        index = accumulator.sample_count
        features: list[FeatureResult] = []
        feature_scores: list[float] = []
        reasons: list[str] = []

        for feature_index, name in enumerate(self.feature_names or []):
            feature = accumulator.loo_feature(
                feature_index, values[feature_index], sample_weight, included=False
            )
            score, feature_alert = self._feature_score(feature, self.threshold)
            feature.score = score
            features.append(feature)
            if feature.present and feature.supported:
                feature_scores.append(score)
                if feature_alert and feature.residual is not None:
                    detail = "constant LOO scale" if math.isinf(score) else f"z={score:.3g}"
                    reasons.append(f"{name}: {detail}, residual={feature.residual:.6g}")

        score = self._aggregate(feature_scores)
        row_result = RowResult(
            uid=str(uid),
            index=index,
            score=score,
            alert=score >= self.threshold if math.isfinite(score) else True,
            features=features,
            reasons=reasons,
        )
        accumulator.add_sample(values, sample_weight)
        return row_result

    def state_size_bytes(self) -> int:
        if self.accumulator is None:
            return 0
        return self.accumulator.state_size_bytes()

    def _feature_score(self, feature: FeatureResult, threshold: float) -> tuple[float, bool]:
        if not feature.present or not feature.supported or feature.residual is None:
            return 0.0, False

        strict_z = feature.z_score
        if strict_z is None:
            score = 0.0
        elif math.isinf(strict_z):
            if self.zero_scale_policy == "zero":
                score = 0.0
            elif self.zero_scale_policy == "global_floor":
                floor = self.regularization_floor * (feature.global_scale or 0.0)
                denominator = max(feature.loo_scale or 0.0, floor)
                score = abs(feature.residual) / denominator if denominator > 0 else math.inf
            else:
                score = math.inf
        elif self.regularization_floor > 0.0:
            floor = self.regularization_floor * (feature.global_scale or 0.0)
            denominator = max(feature.loo_scale or 0.0, floor)
            score = abs(feature.residual) / denominator if denominator > 0 else strict_z
        else:
            score = float(strict_z)

        alert = score >= threshold if math.isfinite(score) else True
        return score, alert

    def _aggregate(self, feature_scores: Sequence[float]) -> float:
        if not feature_scores:
            return 0.0
        if any(math.isinf(score) and score > 0 for score in feature_scores):
            return math.inf
        if self.aggregation == "max":
            return max(feature_scores)
        if self.aggregation == "mean":
            return math.fsum(feature_scores) / len(feature_scores)
        return math.sqrt(math.fsum(score * score for score in feature_scores) / len(feature_scores))

    def evaluate(
        self,
        rows: Any | None = None,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
        *,
        threshold: float | None = None,
        aggregation: str | None = None,
        alert_quantile: float | None = None,
    ) -> AnomalyReport:
        if rows is None:
            raise ValueError(
                "evaluate requires the same rows used by fit/update; the O(F) "
                "state intentionally does not retain samples"
            )

        names, samples = normalize_samples(
            rows, self.feature_names, weights=weights, ids=ids
        )
        if self.accumulator is None:
            self.fit(samples)
        elif self.accumulator.dimension != len(names):
            raise ValueError("feature count does not match detector state")
        assert self.accumulator is not None

        effective_threshold = self.threshold if threshold is None else float(threshold)
        if aggregation is not None:
            if aggregation not in AGGREGATIONS:
                raise ValueError(f"aggregation must be one of {AGGREGATIONS}")
            effective_aggregation = aggregation
        else:
            effective_aggregation = self.aggregation
        effective_quantile = self.alert_quantile if alert_quantile is None else alert_quantile

        row_results: list[RowResult] = []
        for sample in samples:
            features: list[FeatureResult] = []
            feature_scores: list[float] = []
            reasons: list[str] = []

            for feature_index, name in enumerate(names):
                feature = self.accumulator.loo_feature(
                    feature_index, sample.values[feature_index], sample.weight, included=True
                )
                score, feature_alert = self._feature_score(feature, effective_threshold)
                feature.score = score
                features.append(feature)
                if feature.present and feature.supported:
                    feature_scores.append(score)
                    if feature_alert and feature.residual is not None:
                        if math.isinf(score):
                            detail = "constant LOO scale"
                        else:
                            detail = f"z={score:.3g}"
                        reasons.append(f"{name}: {detail}, residual={feature.residual:.6g}")

            score = self._aggregate(feature_scores)
            row = RowResult(
                uid=sample.uid,
                index=sample.index,
                score=score,
                alert=False,
                features=features,
                reasons=reasons,
            )
            row_results.append(row)

        cutoff: float | None = None
        if effective_quantile is not None:
            cutoff = nearest_rank_quantile(
                [row.score for row in row_results], effective_quantile
            )
            for row in row_results:
                row.alert = row.score >= cutoff
        else:
            for row in row_results:
                row.alert = row.score >= effective_threshold

        ordered = sorted(
            row_results,
            key=lambda row: (
                -row.score if row.score == row.score else math.inf,
                row.uid,
                row.index,
            ),
        )
        for rank, row in enumerate(ordered, start=1):
            row.rank = rank

        return AnomalyReport(
            feature_names=list(names),
            rows=row_results,
            threshold=effective_threshold,
            aggregation=effective_aggregation,
            alert_quantile=effective_quantile,
            quantile_cutoff=cutoff,
            ranking=[row.uid for row in ordered],
            alert_ids=[row.uid for row in row_results if row.alert],
        )

    def fit_predict(
        self,
        rows: Any,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
        **evaluate_kwargs: Any,
    ) -> AnomalyReport:
        self.fit(rows, weights=weights, ids=ids)
        return self.evaluate(rows, weights=weights, ids=ids, **evaluate_kwargs)

    def analyze(self, rows: Any, **kwargs: Any) -> AnomalyReport:
        return self.fit_predict(rows, **kwargs)

    def score_samples(
        self,
        rows: Any,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
    ) -> list[float]:
        return [row.score for row in self.evaluate(rows, weights=weights, ids=ids)]

    def predict(
        self,
        rows: Any,
        weights: Sequence[Any] | None = None,
        ids: Sequence[Any] | None = None,
    ) -> list[bool]:
        return [row.alert for row in self.evaluate(rows, weights=weights, ids=ids)]


def parse_number_fast(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    result = float(value)
    if math.isnan(result):
        return None
    if math.isinf(result):
        raise ValueError("feature values must be finite or missing")
    return result


def analyze_rows(
    rows: Any,
    weights: Sequence[Any] | None = None,
    ids: Sequence[Any] | None = None,
    feature_names: Sequence[str] | None = None,
    **detector_kwargs: Any,
) -> AnomalyReport:
    """One-call batch analysis with exact order-independent LOO statistics."""

    detector = LeaveOneOutResidualDetector(
        feature_names=feature_names, **detector_kwargs
    )
    return detector.fit_predict(rows, weights=weights, ids=ids)


def compute_loo_residuals(
    rows: Any,
    weights: Sequence[Any] | None = None,
    ids: Sequence[Any] | None = None,
    feature_names: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Return serializable per-sample LOO residual dictionaries."""

    report = analyze_rows(
        rows, weights=weights, ids=ids, feature_names=feature_names
    )
    return [row.to_dict() for row in report.rows]
