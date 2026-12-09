"""Streaming dominant-period estimation with confirmed-peak hysteresis."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .engine import StreamingAutocorrelator, normalize_batch
from .kernel import correlation_curve
from .peaks import (
    harmonic_score,
    peak_prominence,
    refine_period,
    select_period,
    confidence_for,
    confidence_score_for,
)
from .types import (
    STATUS_CANDIDATE,
    STATUS_CONFIRMED,
    STATUS_INSUFFICIENT,
    STATUS_UNSTABLE,
    CONFIDENCE_UNKNOWN,
    PeakInfo,
    PeriodEstimate,
)


@dataclass(frozen=True)
class EstimatorConfig:
    window_size: int = 8192
    max_lag: int = 1024
    min_lag: int = 2
    min_correlation: float = 0.25
    min_prominence: float = 0.05
    switch_margin: float = 0.08
    switch_persistence: int = 3
    backend: str = "auto"


def peak_at_lag(
    curve: Sequence[float],
    counts: Sequence[int],
    sample_count: int,
    lag: int,
) -> PeakInfo | None:
    if lag < 1 or lag > len(curve):
        return None
    index = lag - 1
    correlation = curve[index]
    if correlation is None or correlation != correlation:  # NaN check
        return None
    correlation = float(correlation)
    prominence = peak_prominence(list(curve), index)
    harmonic = harmonic_score(list(curve), lag)
    pair_count = int(counts[index])
    coverage = min(1.0, pair_count / max(1, sample_count - lag))
    confidence = confidence_for(
        correlation=correlation,
        prominence=prominence,
        coverage=coverage,
        cycles=sample_count / lag,
        harmonic_score=harmonic,
    )
    peak = PeakInfo(
        lag=lag,
        period=refine_period(list(curve), lag),
        correlation=correlation,
        strength=abs(correlation),
        prominence=prominence,
        harmonic_score=harmonic,
        pair_count=pair_count,
        pair_coverage=coverage,
        confidence=confidence,
        score=0.0,
        boundary=index == len(curve) - 1,
    )
    object.__setattr__(peak, "score", confidence_score_for(peak))
    return peak


def estimate_selection(
    curve: list[float],
    counts: list[int],
    sample_count: int,
    backend: str,
    config: EstimatorConfig,
    *,
    committed: PeakInfo | None = None,
    observed_count: int | None = None,
    analysis_count: int | None = None,
) -> PeriodEstimate:
    stats_count = sample_count if analysis_count is None else analysis_count
    selection = select_period(
        curve,
        counts,
        stats_count,
        min_lag=config.min_lag,
        min_correlation=config.min_correlation,
        min_prominence=config.min_prominence,
    )
    current = selection.peak
    primary = current
    status = STATUS_CANDIDATE
    confirmed = False
    detail = selection.reason

    if committed is not None:
        stable_peak = peak_at_lag(curve, counts, stats_count, committed.lag)
        if stable_peak is not None:
            primary = stable_peak
        status = STATUS_CONFIRMED
        confirmed = True
        if current is not None and current.lag != committed.lag:
            detail = (
                f"confirmed lag {committed.lag} retained; "
                f"current free candidate is lag {current.lag}"
            )
    elif current is not None and current.confidence in ("medium", "high"):
        status = STATUS_CONFIRMED
        confirmed = True

    effective_observed = sample_count if observed_count is None else observed_count
    if primary is None:
        return PeriodEstimate(
            period=None,
            lag=None,
            correlation=None,
            strength=None,
            confidence=CONFIDENCE_UNKNOWN,
            confidence_score=0.0,
            status=STATUS_INSUFFICIENT,
            confirmed=False,
            sample_count=sample_count,
            observed_count=effective_observed,
            window_size=config.window_size,
            max_lag=len(curve),
            window_count=stats_count,
            selected_peak=None,
            peaks=selection.peaks,
            committed_lag=committed.lag if committed else None,
            committed_period=committed.period if committed else None,
            backend=backend,
            detail=detail,
        )

    confidence_score = float(primary.score)
    if status == STATUS_CANDIDATE and primary.confidence == CONFIDENCE_UNKNOWN:
        status = STATUS_INSUFFICIENT
    return PeriodEstimate(
        period=primary.period,
        lag=primary.lag,
        correlation=primary.correlation,
        strength=primary.strength,
        confidence=primary.confidence,
        confidence_score=confidence_score,
        status=status,
        confirmed=confirmed,
        sample_count=sample_count,
        observed_count=effective_observed,
        window_size=config.window_size,
        max_lag=len(curve),
        window_count=stats_count,
        selected_peak=current,
        peaks=selection.peaks,
        committed_lag=committed.lag if committed else primary.lag if confirmed else None,
        committed_period=(
            committed.period if committed else primary.period if confirmed else None
        ),
        backend=backend,
        detail=detail,
    )


class StreamingPeriodEstimator:
    """Streaming facade combining a bounded ring and peak commitment."""

    def __init__(
        self,
        window_size: int = 8192,
        max_lag: int = 1024,
        *,
        min_lag: int = 2,
        min_correlation: float = 0.25,
        min_prominence: float = 0.05,
        switch_margin: float = 0.08,
        switch_persistence: int = 3,
        backend: str = "auto",
    ) -> None:
        self.config = EstimatorConfig(
            window_size=window_size,
            max_lag=max_lag,
            min_lag=min_lag,
            min_correlation=min_correlation,
            min_prominence=min_prominence,
            switch_margin=switch_margin,
            switch_persistence=switch_persistence,
            backend=backend,
        )
        self.core = StreamingAutocorrelator(
            window_size=window_size, max_lag=max_lag, backend=backend
        )
        self._committed: PeakInfo | None = None
        self._switch_lag: int | None = None
        self._switch_hits = 0
        self._last_observation_count = -1
        self._last_result: PeriodEstimate | None = None

    @property
    def committed_peak(self) -> PeakInfo | None:
        return self._committed

    @property
    def last_result(self) -> PeriodEstimate | None:
        return self._last_result

    @property
    def sample_count(self) -> int:
        return self.core.sample_count

    def state_bytes(self) -> int:
        return self.core.state_bytes()

    def reset(self) -> None:
        self.core.reset()
        self._committed = None
        self._switch_lag = None
        self._switch_hits = 0
        self._last_observation_count = -1
        self._last_result = None

    def update(self, value: float | None) -> "StreamingPeriodEstimator":
        self.core.update(value)
        return self

    def push(self, value: float | None) -> "StreamingPeriodEstimator":
        return self.update(value)

    def feed(
        self, values: Iterable[float | None], *, estimate: bool = False
    ) -> "StreamingPeriodEstimator" | PeriodEstimate:
        self.core.feed(values)
        if estimate:
            return self.estimate()
        return self

    def update_batch(self, values: Iterable[float | None]) -> PeriodEstimate:
        self.core.feed(values)
        return self.estimate()

    def _observe_commitment(
        self,
        curve: list[float],
        counts: list[int],
        backend: str,
        result: PeriodEstimate,
    ) -> PeriodEstimate:
        count = self.core.sample_count
        advanced = count != self._last_observation_count
        self._last_observation_count = count

        if self._committed is None:
            current = result.selected_peak
            if current is not None and current.confidence in ("medium", "high"):
                self._committed = current
            return result

        committed_lag = self._committed.lag
        current = result.selected_peak
        if current is None or current.lag == committed_lag:
            self._switch_lag = None
            self._switch_hits = 0
            return result

        window_count = self.core.window_count
        stable_committed = peak_at_lag(curve, counts, window_count, committed_lag)
        committed_score = (
            stable_committed.score if stable_committed is not None else self._committed.score
        )
        strong_alternative = (
            current.confidence == "high"
            and current.score > committed_score + self.config.switch_margin
        )
        if strong_alternative and advanced:
            if self._switch_lag == current.lag:
                self._switch_hits += 1
            else:
                self._switch_lag = current.lag
                self._switch_hits = 1
            if self._switch_hits >= self.config.switch_persistence:
                self._committed = current
                self._switch_lag = None
                self._switch_hits = 0
        else:
            self._switch_lag = None
            self._switch_hits = 0
        return result

    def estimate(self) -> PeriodEstimate:
        count = self.core.sample_count
        if count < max(3, self.config.min_lag + 1):
            result = PeriodEstimate(
                period=None,
                lag=None,
                correlation=None,
                strength=None,
                confidence=CONFIDENCE_UNKNOWN,
                confidence_score=0.0,
                status=STATUS_INSUFFICIENT,
                confirmed=False,
                sample_count=count,
                observed_count=self.core.observed_count,
                window_size=self.config.window_size,
                max_lag=self.config.max_lag,
                selected_peak=None,
                peaks=[],
                backend="empty",
                detail="not enough samples for autocorrelation",
            )
            self._last_result = result
            return result

        curve, counts, backend = self.core.curve()
        if not curve:
            result = PeriodEstimate(
                period=None,
                lag=None,
                correlation=None,
                strength=None,
                confidence=CONFIDENCE_UNKNOWN,
                confidence_score=0.0,
                status=STATUS_INSUFFICIENT,
                confirmed=False,
                sample_count=count,
                observed_count=self.core.observed_count,
                window_size=self.config.window_size,
                max_lag=self.config.max_lag,
                selected_peak=None,
                peaks=[],
                backend=backend,
                detail="window has fewer than two samples",
            )
            self._last_result = result
            return result

        result = estimate_selection(
            curve,
            counts,
            count,
            backend,
            self.config,
            committed=self._committed,
            observed_count=self.core.observed_count,
            analysis_count=self.core.window_count,
        )
        result = self._observe_commitment(curve, counts, backend, result)

        if self._committed is not None and result.lag != self._committed.lag:
            stable = peak_at_lag(curve, counts, count, self._committed.lag)
            if stable is not None:
                result = PeriodEstimate(
                    period=stable.period,
                    lag=stable.lag,
                    correlation=stable.correlation,
                    strength=stable.strength,
                    confidence=stable.confidence,
                    confidence_score=stable.score,
                    status=STATUS_CONFIRMED,
                    confirmed=True,
                    sample_count=count,
                    observed_count=self.core.observed_count,
                    window_size=self.config.window_size,
                    max_lag=len(curve),
                    window_count=self.core.window_count,
                    selected_peak=stable,
                    peaks=result.peaks,
                    committed_lag=self._committed.lag,
                    committed_period=self._committed.period,
                    backend=backend,
                    detail="confirmed peak retained despite temporary alternative",
                )
        if self._committed is not None:
            object.__setattr__(result, "confirmed", True)
            object.__setattr__(result, "status", STATUS_CONFIRMED)
            object.__setattr__(result, "committed_lag", self._committed.lag)
            object.__setattr__(result, "committed_period", self._committed.period)
        self._last_result = result
        return result

    def result(self) -> PeriodEstimate:
        return self.estimate()


def batch_autocorrelation(
    values: Sequence[float | None],
    max_lag: int | None = None,
    *,
    backend: str = "auto",
) -> tuple[list[float], list[int], str]:
    numeric, observed = normalize_batch(values)
    n = len(numeric)
    if max_lag is None:
        max_lag = min(1024, max(1, n // 2))
    max_lag = max(1, min(int(max_lag), max(1, n - 1)))
    return correlation_curve(numeric, observed, max_lag, backend=backend)


def batch_estimate(
    values: Sequence[float | None],
    *,
    max_lag: int | None = None,
    min_lag: int = 2,
    min_correlation: float = 0.25,
    min_prominence: float = 0.05,
    backend: str = "auto",
) -> PeriodEstimate:
    """Whole-batch reference using the same curve and selector."""

    numeric, observed = normalize_batch(values)
    n = len(numeric)
    if max_lag is None:
        max_lag = min(1024, max(1, n // 2))
    curve, counts, used_backend = correlation_curve(
        numeric, observed, max(1, min(int(max_lag), max(1, n - 1))), backend=backend
    )
    config = EstimatorConfig(
        window_size=max(4, n),
        max_lag=len(curve),
        min_lag=min_lag,
        min_correlation=min_correlation,
        min_prominence=min_prominence,
        backend=backend,
    )
    return estimate_selection(
        curve,
        counts,
        n,
        used_backend,
        config,
        observed_count=sum(observed),
    )
