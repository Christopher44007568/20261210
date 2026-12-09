"""Deterministic peak finding, fundamental-period scoring and confidence."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_UNKNOWN,
    PeakInfo,
)


@dataclass(frozen=True)
class PeriodSelection:
    peak: PeakInfo | None
    peaks: list[PeakInfo]
    reason: str


def _finite(value: float) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def peak_prominence(curve: list[float], index: int) -> float:
    """Approximate SciPy-style prominence using the nearest higher peak."""

    height = curve[index]
    left_min = height
    j = index - 1
    while j >= 0:
        if _finite(curve[j]) and curve[j] > height:
            break
        if _finite(curve[j]):
            left_min = min(left_min, curve[j])
        j -= 1
    left_prominence = height - left_min

    right_min = height
    j = index + 1
    while j < len(curve):
        if _finite(curve[j]) and curve[j] > height:
            break
        if _finite(curve[j]):
            right_min = min(right_min, curve[j])
        j += 1
    right_prominence = height - right_min
    return max(0.0, min(left_prominence, right_prominence))


def find_local_peaks(
    curve: list[float],
    counts: list[int],
    sample_count: int,
    *,
    min_lag: int = 2,
    min_correlation: float = 0.25,
    min_prominence: float = 0.05,
) -> list[PeakInfo]:
    peaks: list[PeakInfo] = []
    max_lag = len(curve)
    for index, raw_correlation in enumerate(curve):
        lag = index + 1
        if lag < min_lag or lag > max_lag or not _finite(raw_correlation):
            continue
        correlation = float(raw_correlation)
        left_ok = index == 0 or (
            _finite(curve[index - 1]) and correlation >= curve[index - 1]
        )
        right_ok = index == max_lag - 1 or (
            _finite(curve[index + 1]) and correlation >= curve[index + 1]
        )
        if not left_ok or not right_ok:
            continue
        prominence = peak_prominence(curve, index)
        if correlation < min_correlation or prominence < min_prominence:
            continue
        pair_count = int(counts[index]) if index < len(counts) else 0
        possible_pairs = max(1, sample_count - lag)
        coverage = min(1.0, pair_count / possible_pairs)
        confidence = confidence_for(
            correlation=correlation,
            prominence=prominence,
            coverage=coverage,
            cycles=sample_count / lag,
            harmonic_score=0.0,
        )
        peaks.append(
            PeakInfo(
                lag=lag,
                period=float(lag),
                correlation=correlation,
                strength=abs(correlation),
                prominence=prominence,
                harmonic_score=0.0,
                pair_count=pair_count,
                pair_coverage=coverage,
                confidence=confidence,
                score=0.0,
                boundary=index == max_lag - 1,
            )
        )
    peaks.sort(key=lambda item: (-item.correlation, item.lag))
    return peaks


def harmonic_score(curve: list[float], lag: int) -> float:
    values: list[float] = []
    for multiple in range(2, min(6, len(curve) // lag + 1)):
        index = multiple * lag - 1
        if 0 <= index < len(curve) and _finite(curve[index]):
            values.append(max(0.0, float(curve[index])))
    if not values:
        return 0.0
    return sum(values) / len(values)


def refine_period(curve: list[float], lag: int) -> float:
    """Parabolic interpolation around an integer lag, clamped to adjacent lags."""

    index = lag - 1
    if index <= 0 or index >= len(curve) - 1:
        return float(lag)
    y0 = curve[index - 1]
    y1 = curve[index]
    y2 = curve[index + 1]
    if not (_finite(y0) and _finite(y1) and _finite(y2)):
        return float(lag)
    denominator = y0 - 2.0 * y1 + y2
    if denominator >= 0.0:
        return float(lag)
    offset = 0.5 * (y0 - y2) / denominator
    offset = max(-1.0, min(1.0, offset))
    return max(1.0, float(lag) + offset)


def confidence_for(
    *,
    correlation: float,
    prominence: float,
    coverage: float,
    cycles: float,
    harmonic_score: float,
) -> str:
    strength = min(1.0, max(0.0, abs(correlation)))
    if (
        strength >= 0.72
        and prominence >= 0.06
        and coverage >= 0.75
        and cycles >= 4.0
        and harmonic_score >= 0.45
    ):
        return CONFIDENCE_HIGH
    if (
        strength >= 0.50
        and prominence >= 0.05
        and coverage >= 0.50
        and cycles >= 2.0
    ):
        return CONFIDENCE_MEDIUM
    if strength >= 0.25 and cycles >= 1.5:
        return CONFIDENCE_LOW
    return CONFIDENCE_UNKNOWN


def confidence_score_for(peak: PeakInfo) -> float:
    cycle_score = min(1.0, (peak.pair_count + peak.lag) / max(1, peak.lag * 6))
    return min(
        1.0,
        0.42 * peak.strength
        + 0.18 * min(1.0, peak.prominence / 0.4)
        + 0.12 * peak.pair_coverage
        + 0.10 * cycle_score
        + 0.18 * peak.harmonic_score,
    )


def select_period(
    curve: list[float],
    counts: list[int],
    sample_count: int,
    *,
    min_lag: int = 2,
    min_correlation: float = 0.25,
    min_prominence: float = 0.05,
) -> PeriodSelection:
    raw_peaks = find_local_peaks(
        curve,
        counts,
        sample_count,
        min_lag=min_lag,
        min_correlation=min_correlation,
        min_prominence=min_prominence,
    )
    enriched: list[PeakInfo] = []
    for peak in raw_peaks:
        harmonic = harmonic_score(curve, peak.lag)
        refined = refine_period(curve, peak.lag)
        confidence = confidence_for(
            correlation=peak.correlation,
            prominence=peak.prominence,
            coverage=peak.pair_coverage,
            cycles=sample_count / peak.lag,
            harmonic_score=harmonic,
        )
        candidate = PeakInfo(
            lag=peak.lag,
            period=refined,
            correlation=peak.correlation,
            strength=peak.strength,
            prominence=peak.prominence,
            harmonic_score=harmonic,
            pair_count=peak.pair_count,
            pair_coverage=peak.pair_coverage,
            confidence=confidence,
            score=0.0,
            boundary=peak.boundary,
        )
        score = confidence_score_for(candidate)
        object.__setattr__(candidate, "score", score)
        enriched.append(candidate)

    if not enriched:
        return PeriodSelection(None, [], "no local autocorrelation peak passed thresholds")

    strongest = max(item.correlation for item in enriched)
    comparable = [
        item
        for item in enriched
        if item.correlation >= max(min_correlation, strongest - 0.12)
    ]
    comparable.sort(key=lambda item: item.lag)

    def is_harmonic_of_smaller(candidate: PeakInfo) -> bool:
        for smaller in comparable:
            if smaller.lag >= candidate.lag:
                continue
            ratio = candidate.lag / smaller.lag
            if abs(ratio - round(ratio)) > 0.02 * max(1, round(ratio)):
                continue
            if smaller.correlation + 0.08 >= candidate.correlation:
                return True
        return False

    fundamental_candidates = [
        item for item in comparable if not is_harmonic_of_smaller(item)
    ]
    chosen_pool = fundamental_candidates or comparable
    chosen = max(chosen_pool, key=lambda item: (item.score, -item.lag))

    ordered_peaks = sorted(enriched, key=lambda item: (-item.score, item.lag))
    reason = "fundamental peak selected from harmonic-compatible local maxima"
    return PeriodSelection(chosen, ordered_peaks[:12], reason)
