"""Gradient accumulation with sum-then-divide semantics."""

from __future__ import annotations

from typing import Sequence


class GradientAccumulator:
    """Accumulate unnormalized gradient sums across micro-batches.

    Each micro-batch contributes ``grad_sum`` (sum of per-sample gradients)
    and ``n_samples``.  The committed gradient is ``grad_sum / total_samples``
    exactly once per optimizer step.  This avoids the mean-of-means bias when
    micro-batch sizes are unequal.
    """

    def __init__(self, size: int):
        self.size = size
        self.grad_sum: list[float] = [0.0] * size
        self.total_samples = 0
        self.micro_batches = 0

    def add_sum(self, grad_sum: Sequence[float], n_samples: int) -> None:
        if len(grad_sum) != self.size:
            raise ValueError("gradient length does not match accumulator size")
        if n_samples < 0:
            raise ValueError("n_samples must be non-negative")
        for i, value in enumerate(grad_sum):
            self.grad_sum[i] += float(value)
        self.total_samples += int(n_samples)
        self.micro_batches += 1

    def add_weighted(self, grad: Sequence[float], weight: float = 1.0) -> None:
        """Add a weighted vector (used for synthetic/equal-weight streams)."""
        if len(grad) != self.size:
            raise ValueError("gradient length does not match accumulator size")
        for i, value in enumerate(grad):
            self.grad_sum[i] += float(value) * weight
        self.total_samples += 1
        self.micro_batches += 1

    def normalized(self) -> list[float]:
        if self.total_samples == 0:
            raise RuntimeError("cannot normalize an empty accumulation window")
        inv = 1.0 / self.total_samples
        return [value * inv for value in self.grad_sum]

    def is_empty(self) -> bool:
        return self.micro_batches == 0

    def reset(self) -> None:
        self.grad_sum = [0.0] * self.size
        self.total_samples = 0
        self.micro_batches = 0

    def state(self) -> dict:
        return {
            "grad_sum": list(self.grad_sum),
            "total_samples": self.total_samples,
            "micro_batches": self.micro_batches,
        }

    def load_state(self, state: dict) -> None:
        if len(state["grad_sum"]) != self.size:
            raise ValueError("checkpoint accumulator size mismatch")
        self.grad_sum = [float(v) for v in state["grad_sum"]]
        self.total_samples = int(state["total_samples"])
        self.micro_batches = int(state["micro_batches"])
