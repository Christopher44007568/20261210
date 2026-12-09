"""Deterministic signal generators for acceptance tests and benchmarks."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Iterator


@dataclass(frozen=True)
class Scenario:
    name: str
    values: list[float | None]
    expected_period: int | None
    description: str
    require_detection: bool = True
    min_confidence: str = "medium"


def _noise(rng: random.Random, scale: float) -> float:
    # Deterministic triangular-ish noise without relying on numpy.
    return scale * (rng.random() + rng.random() - 1.0)


def sine_values(
    n: int,
    period: int = 24,
    *,
    amplitude: float = 1.0,
    noise: float = 0.04,
    seed: int = 20261210,
    harmonic: float = 0.0,
) -> list[float]:
    rng = random.Random(seed)
    values: list[float] = []
    for i in range(n):
        phase = 2.0 * math.pi * i / period
        signal = math.sin(phase) + harmonic * math.sin(2.0 * phase)
        values.append(amplitude * signal + _noise(rng, noise * amplitude))
    return values


def trend_values(
    n: int = 4096,
    period: int = 32,
    *,
    trend_slope: float = 0.0025,
    trend_curvature: float = 0.0,
    amplitude: float = 1.0,
    noise: float = 0.05,
    seed: int = 11,
) -> list[float]:
    rng = random.Random(seed)
    values: list[float] = []
    for i in range(n):
        phase = 2.0 * math.pi * i / period
        trend = trend_slope * i + trend_curvature * (i - n / 2) ** 2 / n
        values.append(
            trend + amplitude * math.sin(phase) + _noise(rng, noise)
        )
    return values


def missing_values(
    n: int = 4096,
    period: int = 28,
    *,
    missing_rate: float = 0.10,
    amplitude: float = 1.0,
    noise: float = 0.05,
    seed: int = 23,
) -> list[float | None]:
    rng = random.Random(seed)
    values: list[float | None] = []
    for i in range(n):
        if rng.random() < missing_rate:
            values.append(None)
            continue
        phase = 2.0 * math.pi * i / period
        values.append(amplitude * math.sin(phase) + _noise(rng, noise))
    return values


def tiny_amplitude_values(
    n: int = 4096,
    period: int = 20,
    *,
    amplitude: float = 1e-7,
    noise: float = 1e-9,
    offset: float = 0.0,
    seed: int = 31,
) -> list[float]:
    return [
        offset
        + amplitude * math.sin(2.0 * math.pi * i / period)
        + _noise(random.Random(seed + i), noise)
        for i in range(n)
    ]


def amplitude_change_values(
    n: int = 4096,
    period: int = 24,
    *,
    first_amplitude: float = 1.0,
    second_amplitude: float = 0.05,
    change_at: float = 0.5,
    noise: float = 0.03,
    seed: int = 41,
) -> list[float]:
    rng = random.Random(seed)
    cut = int(n * change_at)
    values: list[float] = []
    for i in range(n):
        amplitude = first_amplitude if i < cut else second_amplitude
        phase = 2.0 * math.pi * i / period
        values.append(amplitude * math.sin(phase) + _noise(rng, noise))
    return values


def nonstationary_window_values(
    n: int = 6000,
    periods: tuple[int, ...] = (18, 32, 48),
    *,
    noise: float = 0.04,
    seed: int = 53,
) -> list[float]:
    rng = random.Random(seed)
    values: list[float] = []
    segment = n // len(periods)
    for segment_index, period in enumerate(periods):
        start = segment_index * segment
        end = n if segment_index == len(periods) - 1 else start + segment
        for i in range(start, end):
            phase = 2.0 * math.pi * (i - start) / period
            values.append(math.sin(phase) + _noise(rng, noise))
    return values


def long_run_values(
    n: int = 200_000,
    period: int = 37,
    *,
    noise: float = 0.08,
    seed: int = 61,
) -> Iterator[float]:
    rng = random.Random(seed)
    for i in range(n):
        phase = 2.0 * math.pi * i / period
        yield math.sin(phase) + _noise(rng, noise)


def constant_values(n: int = 2048, value: float = 3.5) -> list[float]:
    return [value] * n


def standard_scenarios() -> list[Scenario]:
    return [
        Scenario(
            "sine",
            sine_values(4096, 24, seed=101),
            24,
            "clean sinusoid with noise",
            min_confidence="high",
        ),
        Scenario(
            "trend",
            trend_values(4096, 32, trend_slope=0.003, seed=102),
            32,
            "strong linear trend remains in the observation stream",
            min_confidence="high",
        ),
        Scenario(
            "missing",
            missing_values(4096, 28, missing_rate=0.12, seed=103),
            28,
            "12% explicit missing sample positions",
            min_confidence="high",
        ),
        Scenario(
            "tiny_amplitude",
            tiny_amplitude_values(4096, 20, amplitude=1e-8, noise=1e-10, seed=104),
            20,
            "periodic amplitude is eight orders below unit scale",
            min_confidence="high",
        ),
        Scenario(
            "amplitude_change",
            amplitude_change_values(4096, 24, seed=105),
            24,
            "same period with a twenty-fold amplitude step",
            min_confidence="medium",
        ),
        Scenario(
            "harmonic",
            sine_values(4096, 24, harmonic=0.8, noise=0.02, seed=106),
            24,
            "harmonically rich waveform; fundamental must win over multiples",
            min_confidence="high",
        ),
        Scenario(
            "constant",
            constant_values(2048),
            None,
            "constant stream has no identifiable period",
            require_detection=False,
            min_confidence="unknown",
        ),
    ]
