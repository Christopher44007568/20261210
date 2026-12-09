"""Shared numerical core for dynamic gradient clipping.

The reference and the communication-optimized clippers both call these exact
functions in the same order, so their parameter trajectories are identical by
construction.  Everything is computed in float64 with ``math.fsum`` so that
high-dynamic-range gradients neither overflow nor lose low-magnitude
contributions, and so that the summation order is fixed (shard-index order).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple


def is_effective(value: float) -> bool:
    """An element is *effective* when it is finite and non-zero."""
    return math.isfinite(value) and value != 0.0


@dataclass(frozen=True)
class ShardStats:
    """Sufficient statistics of one gradient shard."""

    sumsq: float  # sum of squares of effective elements (float64)
    count: int  # number of effective elements


def compute_shard_stats(grad: Sequence[float]) -> ShardStats:
    """Statistics of a single shard.  Empty and all-zero shards are valid and
    contribute ``ShardStats(0.0, 0)``; they are never skipped."""
    sumsq = math.fsum(x * x for x in grad if is_effective(x))
    count = sum(1 for x in grad if is_effective(x))
    return ShardStats(sumsq, count)


def combine_ordered(pairs: Sequence[Tuple[float, float]]) -> Tuple[float, int]:
    """Combine ``(sumsq, count)`` pairs in shard-index order.

    Used by both implementations so the reduction order -- and therefore the
    exact floating-point result -- is identical.
    """
    total_sumsq = math.fsum(p[0] for p in pairs)
    total_count = int(math.fsum(p[1] for p in pairs))
    return total_sumsq, total_count


class DynamicThreshold:
    """Rolling-window median threshold.

    ``threshold = gamma * median(last ``window`` observed global norms)``.

    The median tolerates any burst of outliers shorter than half the window
    without moving at all, and any anomaly is forgotten completely once it
    leaves the window.  Normal elements can therefore never be permanently
    shrunk because of one abnormal step, and outlier steps are absorbed by
    the statistic rather than deleted from the history.
    """

    def __init__(self, window: int = 64, gamma: float = 1.5) -> None:
        if window < 1:
            raise ValueError("window must be >= 1")
        self.window = window
        self.gamma = float(gamma)
        self._history: deque[float] = deque(maxlen=window)

    def threshold(self) -> Optional[float]:
        """Threshold for the *next* step, from past observations only.

        Returns ``None`` before the first observation (no clipping yet).
        """
        if not self._history:
            return None
        ordered = sorted(self._history)
        n = len(ordered)
        mid = n // 2
        if n % 2:
            median = ordered[mid]
        else:
            median = (ordered[mid - 1] + ordered[mid]) / 2.0
        return self.gamma * median

    def observe(self, norm: float) -> None:
        self._history.append(norm)

    def snapshot(self) -> Tuple[float, ...]:
        return tuple(self._history)


def compute_scale(norm: float, threshold: Optional[float]) -> float:
    """Fresh clip scale for the current step.

    Never reuses a stale value: it is a pure function of *this* step's global
    norm and the threshold derived from the history up to the previous step.
    """
    if norm == 0.0 or threshold is None or threshold <= 0.0:
        return 1.0
    return min(1.0, threshold / norm)


@dataclass
class StepResult:
    clipped: List[List[float]]  # clipped gradient, one list per shard
    scale: float  # clip scale actually applied this step
    norm: float  # global gradient norm of this step
    count: int  # global effective-element count of this step
    threshold: Optional[float]  # dynamic threshold used this step


class ClipperBase:
    """Shared step logic; subclasses differ only in the collective used to
    reduce the per-shard statistics."""

    def __init__(self, communicator, window: int = 64, gamma: float = 1.5,
                 checks: bool = True) -> None:
        self.comm = communicator
        self.threshold_state = DynamicThreshold(window=window, gamma=gamma)
        self.checks = checks
        self.step_index = 0

    def _reduce_stats(self, stats: List[ShardStats]) -> Tuple[float, int]:
        raise NotImplementedError

    def step(self, shards: List[Sequence[float]]) -> StepResult:
        # Statistics are computed for *every* shard, including empty and
        # zero-norm ones: skipping shards is not allowed.
        stats = [compute_shard_stats(g) for g in shards]
        if self.checks:
            for shard in shards:
                for x in shard:
                    if not math.isfinite(x):
                        raise ValueError("non-finite gradient element")

        total_sumsq, total_count = self._reduce_stats(stats)
        norm = math.sqrt(total_sumsq)
        threshold = self.threshold_state.threshold()
        scale = compute_scale(norm, threshold)
        self.threshold_state.observe(norm)

        clipped = [[scale * x for x in shard] for shard in shards]

        if self.checks:
            # Extra mathematical checks (allowed and cheap, O(1)):
            if not (0.0 < scale <= 1.0):
                raise AssertionError("clip scale out of range")
            if total_count != sum(s.count for s in stats):
                raise AssertionError("effective-element count mismatch")
            if abs(math.sqrt(math.fsum(scale * scale * s.sumsq for s in stats))
                   - scale * norm) > 1e-12 * max(1.0, scale * norm):
                raise AssertionError("clipped norm inconsistent with scale")

        self.step_index += 1
        return StepResult(clipped, scale, norm, total_count, threshold)
