"""Reference schemes: the conventional truncation updater and the fp64 oracle."""

from __future__ import annotations

import struct
from typing import Sequence

from .format import LPFormat, f64_to_bits, bits_to_f64
from .updater import BaseVectorUpdater


def _truncate_scalar_reference(value: float, mantissa_bits: int) -> float:
    """Straightforward scalar truncation cast (the canonical baseline scheme).

    This is the clear, unoptimized reference implementation of the
    "截断舍入方案": one struct round-trip per value, explicit sign handling.
    It is deliberately written in the most direct style so the throughput
    comparison against the fused/optimized SR kernel reflects an ordinary
    reference scheme versus a production kernel.
    """
    if value == 0.0:
        return 0.0
    magnitude = value if value > 0.0 else -value
    bits = struct.unpack("<Q", struct.pack("<d", magnitude))[0]
    discard = 52 - mantissa_bits
    bits = bits & ~((1 << discard) - 1)
    rounded = struct.unpack("<d", struct.pack("<Q", bits))[0]
    return -rounded if value < 0.0 else rounded


class TruncationUpdater(BaseVectorUpdater):
    """The truncation-rounding low-precision updater (throughput baseline)."""

    policy = "truncate"

    def _apply(self, grad: Sequence[float], lr: float, beta: float) -> None:
        m = self.fmt.mantissa_bits
        truncate = _truncate_scalar_reference
        for i in range(self.n):
            momentum_value = beta * self.mom[i] + grad[i]
            self.mom[i] = momentum_value
            candidate = self.p[i] - lr * momentum_value
            self.p[i] = truncate(candidate, m)


class HighPrecisionUpdater(BaseVectorUpdater):
    """Float64 reference trainer: the same update math with no rounding."""

    policy = "float64-reference"

    def __init__(self, params: Sequence[float], **kwargs):
        # The reference is always full binary64; the width only labels config.
        kwargs.setdefault("mantissa_bits", 52)
        super().__init__(params, **kwargs)
        self.fmt = LPFormat(52, name="float64")

    def _apply(self, grad: Sequence[float], lr: float, beta: float) -> None:
        for i in range(self.n):
            momentum_value = beta * self.mom[i] + grad[i]
            self.mom[i] = momentum_value
            self.p[i] = self.p[i] - lr * momentum_value


def relative_error(actual: Sequence[float], reference: Sequence[float],
                   floor: float = 0.0) -> float:
    """Norm-relative error ``||a-b||_2 / max(||b||_2, floor)``."""
    num = 0.0
    den = 0.0
    for a, b in zip(actual, reference):
        delta = a - b
        num += delta * delta
        den += b * b
    return (num ** 0.5) / max(den ** 0.5, floor)


def max_relative_error(actual: Sequence[float], reference: Sequence[float],
                       scale_floor: float = 1e-12) -> float:
    """Max per-element relative error with a scale-relative denominator."""
    scale = max((abs(b) for b in reference), default=0.0)
    denom_floor = max(scale * 1e-6, scale_floor)
    worst = 0.0
    for a, b in zip(actual, reference):
        err = abs(a - b) / max(abs(b), denom_floor)
        if err > worst:
            worst = err
    return worst
