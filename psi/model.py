"""Data structures and stable status vocabulary for the PSI component.

The whole report is JSON-serializable plain data (dataclasses + lists), so
it can be persisted, compared across runs and merged without keeping any
historical sample rows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

# Per-bin lifecycle status.  Empty bins are first-class report entries;
# they are never dropped or merged away.
BIN_POPULATED = "populated"
BIN_BASE_EMPTY = "base_empty"
BIN_CURRENT_EMPTY = "current_empty"
BIN_BOTH_EMPTY = "both_empty"
BIN_STRUCTURAL_EMPTY = "structural_empty"

# Feature-level stability verdict (standard credit-scoring PSI bands).
LEVEL_STABLE = "stable"        # PSI < stable_max (default 0.10)
LEVEL_WATCH = "watch"          # stable_max <= PSI < watch_max (default 0.25)
LEVEL_UNSTABLE = "unstable"    # PSI >= watch_max
LEVEL_NON_FINITE = "non_finite"  # strict zero policy hit a one-sided empty bin

ZERO_EPSILON = "epsilon"
ZERO_STRICT = "strict"
ZERO_SMOOTH = "smooth"
ZERO_POLICIES = (ZERO_EPSILON, ZERO_STRICT, ZERO_SMOOTH)

AGG_MEAN = "mean"
AGG_MAX = "max"
AGG_RMS = "rms"


def is_finite_number(value: Any) -> bool:
    """True for real int/float values (including numpy scalar subclasses)."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def json_safe(value: Any) -> Any:
    """Convert non-JSON-native floats (inf/nan) into stable strings/None."""
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "+Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


@dataclass(frozen=True)
class BinReport:
    """One bin in one feature's PSI breakdown."""

    index: int
    lower: float | None
    upper: float | None
    interval: str
    base_count: int
    current_count: int
    base_proportion: float
    current_proportion: float
    contribution: float
    status: str
    structural_empty: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "lower": self.lower,
            "upper": self.upper,
            "interval": self.interval,
            "base_count": self.base_count,
            "current_count": self.current_count,
            "base_proportion": self.base_proportion,
            "current_proportion": self.current_proportion,
            "contribution": self.contribution,
            "status": self.status,
            "structural_empty": self.structural_empty,
        }


@dataclass
class FeaturePSI:
    """Full PSI result for a single feature."""

    name: str
    n_bins: int
    strategy: str
    cuts: list[float]
    bins: list[BinReport] = field(default_factory=list)
    base_total: int = 0
    current_total: int = 0
    base_invalid: int = 0
    current_invalid: int = 0
    psi: float = 0.0
    psi_finite: bool = True
    zero_policy: str = ZERO_EPSILON
    zero_epsilon: float = 1e-12
    smooth_alpha: float = 1.0
    stable_max: float = 0.10
    watch_max: float = 0.25
    level: str = LEVEL_STABLE
    aggregation_note: str = ""

    @property
    def max_contribution(self) -> float:
        return max((b.contribution for b in self.bins), default=0.0)

    @property
    def empty_bin_indices(self) -> list[int]:
        return [b.index for b in self.bins if b.status != BIN_POPULATED]

    @property
    def structural_empty_indices(self) -> list[int]:
        return [b.index for b in self.bins if b.structural_empty]

    def bin(self, index: int) -> BinReport:
        return self.bins[index]

    def to_dict(self) -> dict[str, Any]:
        return json_safe(
            {
                "name": self.name,
                "n_bins": self.n_bins,
                "strategy": self.strategy,
                "cuts": list(self.cuts),
                "base_total": self.base_total,
                "current_total": self.current_total,
                "base_invalid": self.base_invalid,
                "current_invalid": self.current_invalid,
                "psi": self.psi,
                "psi_finite": self.psi_finite,
                "zero_policy": self.zero_policy,
                "zero_epsilon": self.zero_epsilon,
                "smooth_alpha": self.smooth_alpha,
                "thresholds": {"stable_max": self.stable_max, "watch_max": self.watch_max},
                "level": self.level,
                "max_contribution": self.max_contribution,
                "empty_bin_indices": self.empty_bin_indices,
                "structural_empty_indices": self.structural_empty_indices,
                "bins": [b.to_dict() for b in self.bins],
            }
        )

    def to_json(self, indent: int | None = 2) -> str:
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


@dataclass
class PSIReport:
    """Multi-feature PSI report.

    Every feature keeps its own bin breakdown.  Aggregates are convenience
    views only; callers must inspect per-feature results because a good mean
    can hide a single mis-binned / drifted feature.
    """

    features: list[FeaturePSI] = field(default_factory=list)
    aggregation: str = AGG_MAX
    stable_max: float = 0.10
    watch_max: float = 0.25

    def feature(self, name: str) -> FeaturePSI:
        for feature in self.features:
            if feature.name == name:
                return feature
        raise KeyError(f"unknown feature: {name!r}")

    def names(self) -> list[str]:
        return [f.name for f in self.features]

    def values(self) -> dict[str, float]:
        return {f.name: f.psi for f in self.features}

    @property
    def psi_mean(self) -> float:
        if not self.features:
            return 0.0
        return math.fsum(f.psi for f in self.features if f.psi_finite) / len(self.features)

    @property
    def psi_max(self) -> float:
        if not self.features:
            return 0.0
        return max(f.psi for f in self.features)

    @property
    def psi_rms(self) -> float:
        if not self.features:
            return 0.0
        return math.sqrt(math.fsum(f.psi * f.psi for f in self.features) / len(self.features))

    def aggregate(self, mode: str | None = None) -> float:
        mode = mode or self.aggregation
        if mode == AGG_MEAN:
            return self.psi_mean
        if mode == AGG_RMS:
            return self.psi_rms
        return self.psi_max

    @property
    def level(self) -> str:
        if any(not f.psi_finite for f in self.features):
            return LEVEL_NON_FINITE
        worst = LEVEL_STABLE
        for feature in self.features:
            if feature.level == LEVEL_UNSTABLE:
                return LEVEL_UNSTABLE
            if feature.level == LEVEL_WATCH:
                worst = LEVEL_WATCH
        return worst

    def unstable_features(self) -> list[str]:
        return [f.name for f in self.features if f.level == LEVEL_UNSTABLE or not f.psi_finite]

    def to_dict(self) -> dict[str, Any]:
        return json_safe(
            {
                "tool": "psi.PSIReport",
                "aggregation": self.aggregation,
                "thresholds": {"stable_max": self.stable_max, "watch_max": self.watch_max},
                "psi_mean": self.psi_mean,
                "psi_max": self.psi_max,
                "psi_rms": self.psi_rms,
                "level": self.level,
                "unstable_features": self.unstable_features(),
                "features": [f.to_dict() for f in self.features],
            }
        )

    def to_json(self, indent: int | None = 2) -> str:
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)
