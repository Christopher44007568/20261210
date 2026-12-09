"""Public result types and stable confidence labels."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


CONFIDENCE_UNKNOWN = "unknown"
CONFIDENCE_LOW = "low"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_HIGH = "high"

STATUS_INSUFFICIENT = "insufficient"
STATUS_CANDIDATE = "candidate"
STATUS_CONFIRMED = "confirmed"
STATUS_UNSTABLE = "unstable"


@dataclass(frozen=True)
class PeakInfo:
    """One autocorrelation peak in sample-index units."""

    lag: int
    period: float
    correlation: float
    strength: float
    prominence: float
    harmonic_score: float
    pair_count: int
    pair_coverage: float
    confidence: str
    score: float
    boundary: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "lag": self.lag,
            "period": self.period,
            "correlation": self.correlation,
            "autocorrelation": self.correlation,
            "strength": self.strength,
            "prominence": self.prominence,
            "harmonic_score": self.harmonic_score,
            "pair_count": self.pair_count,
            "pair_coverage": self.pair_coverage,
            "confidence": self.confidence,
            "score": self.score,
            "boundary": self.boundary,
        }


@dataclass
class PeriodEstimate:
    """Current period estimate and its evidence state."""

    period: float | None
    lag: int | None
    correlation: float | None
    strength: float | None
    confidence: str
    confidence_score: float
    status: str
    confirmed: bool
    sample_count: int
    observed_count: int
    window_size: int
    max_lag: int
    selected_peak: PeakInfo | None
    peaks: list[PeakInfo] = field(default_factory=list)
    window_count: int = 0
    committed_lag: int | None = None
    committed_period: float | None = None
    backend: str = "python"
    detail: str = ""

    @property
    def confidence_status(self) -> str:
        return self.confidence

    def to_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "period_samples": self.lag,
            "lag": self.lag,
            "correlation": self.correlation,
            "autocorrelation": self.correlation,
            "strength": self.strength,
            "confidence": self.confidence,
            "confidence_level": self.confidence,
            "confidence_status": self.confidence,
            "confidence_score": self.confidence_score,
            "status": self.status,
            "confirmed": self.confirmed,
            "sample_count": self.sample_count,
            "observed_count": self.observed_count,
            "window_size": self.window_size,
            "window_count": self.window_count,
            "max_lag": self.max_lag,
            "committed_lag": self.committed_lag,
            "committed_period": self.committed_period,
            "backend": self.backend,
            "detail": self.detail,
            "peaks": [peak.to_dict() for peak in self.peaks],
        }
