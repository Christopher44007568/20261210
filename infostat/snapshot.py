"""Immutable published snapshots and JSON-safe reports."""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .mathcore import MetricBundle, compute_metrics, conditional_breakdown


def format_label(label: Any) -> str:
    """Render a category label for reports/JSON (the missing sentinel included)."""
    if label is None:
        return "<None>"
    if isinstance(label, float) and label != label:  # NaN
        return "<NaN>"
    return str(label)


@dataclass(frozen=True, slots=True)
class MetricReport:
    """All headline information quantities for one published snapshot."""

    total: int
    missing_total: int
    missing_x: int
    missing_y: int
    missing_both: int
    distinct_x: int
    distinct_y: int
    distinct_pairs: int
    base: str
    entropy_x: float
    entropy_y: float
    entropy_joint: float
    mutual_information: float
    conditional_entropy_x_given_y: float
    conditional_entropy_y_given_x: float
    consistency_residual: float
    max_entropy_x: float
    max_entropy_y: float
    max_entropy_joint: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "missing": {
                "total": self.missing_total,
                "x": self.missing_x,
                "y": self.missing_y,
                "both": self.missing_both,
            },
            "categories": {
                "distinct_x": self.distinct_x,
                "distinct_y": self.distinct_y,
                "distinct_pairs": self.distinct_pairs,
            },
            "base": self.base,
            "entropy_x": self.entropy_x,
            "entropy_y": self.entropy_y,
            "entropy_joint": self.entropy_joint,
            "mutual_information": self.mutual_information,
            "conditional_entropy_x_given_y": self.conditional_entropy_x_given_y,
            "conditional_entropy_y_given_x": self.conditional_entropy_y_given_x,
            "consistency_residual": self.consistency_residual,
            "max_entropy": {
                "x": self.max_entropy_x,
                "y": self.max_entropy_y,
                "joint": self.max_entropy_joint,
            },
        }

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


@dataclass(frozen=True, slots=True)
class MissingInfo:
    total: int = 0
    x: int = 0
    y: int = 0
    both: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"total": self.total, "x": self.x, "y": self.y, "both": self.both}


class Snapshot:
    """An immutable point-in-time view of a :class:`InformationStats`.

    Count mappings are copied at publish time and exposed through
    ``MappingProxyType``; later updates to the originating collector (including
    brand-new categories) cannot reach a published snapshot.
    """

    __slots__ = (
        "_joint",
        "_marginal_x",
        "_marginal_y",
        "_missing",
        "_base_name",
        "_divisor",
        "_revision",
        "_report",
    )

    def __init__(
        self,
        *,
        joint: Mapping[tuple[object, object], int],
        marginal_x: Mapping[object, int],
        marginal_y: Mapping[object, int],
        missing: MissingInfo,
        base_name: str,
        divisor: float,
        revision: int,
    ) -> None:
        self._joint = MappingProxyType(dict(joint))
        self._marginal_x = MappingProxyType(dict(marginal_x))
        self._marginal_y = MappingProxyType(dict(marginal_y))
        self._missing = missing
        self._base_name = base_name
        self._divisor = divisor
        self._revision = revision
        bundle = compute_metrics(
            self._joint,
            self._marginal_x,
            self._marginal_y,
            sum(self._marginal_x.values()),
            divisor,
        )
        self._report = _build_report(bundle, missing, base_name, divisor)

    @property
    def joint(self) -> Mapping[tuple[object, object], int]:
        return self._joint

    @property
    def marginal_x(self) -> Mapping[object, int]:
        return self._marginal_x

    @property
    def marginal_y(self) -> Mapping[object, int]:
        return self._marginal_y

    @property
    def missing(self) -> MissingInfo:
        return self._missing

    @property
    def base(self) -> str:
        return self._base_name

    @property
    def revision(self) -> int:
        return self._revision

    def report(self) -> MetricReport:
        return self._report

    def conditional_breakdown(self, given: str = "y") -> list[dict[str, Any]]:
        """Per-condition conditional entropy rows (see mathcore)."""
        condition = self._marginal_y if given == "y" else self._marginal_x
        return conditional_breakdown(self._joint, condition, given, self._divisor)

    def __repr__(self) -> str:
        report = self._report
        return (
            "Snapshot("
            f"revision={self._revision}, pairs={report.distinct_pairs}, "
            f"H_joint={report.entropy_joint:.12g}, MI={report.mutual_information:.12g})"
        )


def _build_report(
    bundle: MetricBundle, missing: MissingInfo, base_name: str, divisor: float
) -> MetricReport:
    import math

    return MetricReport(
        total=bundle.total,
        missing_total=missing.total,
        missing_x=missing.x,
        missing_y=missing.y,
        missing_both=missing.both,
        distinct_x=bundle.distinct_x,
        distinct_y=bundle.distinct_y,
        distinct_pairs=bundle.distinct_pairs,
        base=base_name,
        entropy_x=bundle.entropy_x,
        entropy_y=bundle.entropy_y,
        entropy_joint=bundle.entropy_joint,
        mutual_information=bundle.mutual_information,
        conditional_entropy_x_given_y=bundle.conditional_x_given_y,
        conditional_entropy_y_given_x=bundle.conditional_y_given_x,
        consistency_residual=bundle.consistency_residual,
        max_entropy_x=(math.log(bundle.distinct_x) / divisor) if bundle.distinct_x else 0.0,
        max_entropy_y=(math.log(bundle.distinct_y) / divisor) if bundle.distinct_y else 0.0,
        max_entropy_joint=(math.log(bundle.distinct_pairs) / divisor) if bundle.distinct_pairs else 0.0,
    )


def report_to_json(report: MetricReport) -> str:
    return report.to_json()
