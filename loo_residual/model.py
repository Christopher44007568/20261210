"""Data structures for leave-one-out residual reports."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class FeatureResult:
    """Leave-one-out statistics for one feature of one sample."""

    name: str
    value: float | None
    present: bool
    supported: bool
    weight: float
    total_weight: float | None = None
    leave_out_weight: float | None = None
    loo_mean: float | None = None
    residual: float | None = None
    loo_variance: float | None = None
    loo_scale: float | None = None
    global_scale: float | None = None
    z_score: float | None = None
    score: float = 0.0
    constant_exclusion: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RowResult:
    """Anomaly result for one stable sample occurrence."""

    uid: str
    index: int
    score: float
    alert: bool
    features: list[FeatureResult] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "index": self.index,
            "score": self.score,
            "alert": self.alert,
            "rank": self.rank,
            "reasons": self.reasons,
            "features": [feature.to_dict() for feature in self.features],
        }


@dataclass
class AnomalyReport:
    """Order-independent report for a complete sample set."""

    feature_names: list[str]
    rows: list[RowResult]
    threshold: float
    aggregation: str
    alert_quantile: float | None = None
    quantile_cutoff: float | None = None
    ranking: list[str] = field(default_factory=list)
    alert_ids: list[str] = field(default_factory=list)

    @property
    def n_samples(self) -> int:
        return len(self.rows)

    @property
    def n_features(self) -> int:
        return len(self.feature_names)

    @property
    def n_alerts(self) -> int:
        return sum(row.alert for row in self.rows)

    def by_id(self) -> dict[str, RowResult]:
        return {row.uid: row for row in self.rows}

    def top(self, count: int = 10) -> list[RowResult]:
        ordered = sorted(
            self.rows,
            key=lambda row: (
                -row.score if row.score == row.score else float("inf"),
                row.uid,
                row.index,
            ),
        )
        return ordered[:count]

    def to_dict(self) -> dict[str, Any]:
        scores = [row.score for row in self.rows]
        return {
            "feature_names": self.feature_names,
            "n_samples": self.n_samples,
            "n_features": self.n_features,
            "n_alerts": self.n_alerts,
            "threshold": self.threshold,
            "aggregation": self.aggregation,
            "alert_quantile": self.alert_quantile,
            "quantile_cutoff": self.quantile_cutoff,
            "ranking": self.ranking,
            "alert_ids": self.alert_ids,
            "max_score": max(scores) if scores else 0.0,
            "rows": [row.to_dict() for row in self.rows],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            indent=indent,
            allow_nan=True,
        )
