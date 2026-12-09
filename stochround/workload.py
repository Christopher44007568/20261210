"""Deterministic CPU workloads: a tiny tanh MLP and synthetic gradient streams."""

from __future__ import annotations

import math
import random
from typing import Sequence

from .prng import counter_word


def generate_dataset(seed: int = 20261210, n_samples: int = 64,
                     d_in: int = 6) -> tuple[list[list[float]], list[float]]:
    """Generate a fixed regression dataset with a tanh teacher."""
    rng = random.Random(seed)
    teacher_w = [rng.uniform(-1.0, 1.0) for _ in range(d_in)]
    x_rows: list[list[float]] = []
    y_values: list[float] = []
    for _ in range(n_samples):
        row = [rng.gauss(0.0, 1.0) for _ in range(d_in)]
        logit = sum(w * x for w, x in zip(teacher_w, row)) * 0.8
        y = math.tanh(logit) + rng.gauss(0.0, 0.02)
        x_rows.append(row)
        y_values.append(y)
    return x_rows, y_values


class TinyMLP:
    """Single-hidden-layer tanh MLP with a flat parameter vector.

    Layout of ``theta``::
        W1: h*d_in row-major (hidden row j, input k at index j*d_in + k)
        b1: h
        W2: h     (single output row)
        b2: 1
    """

    def __init__(self, d_in: int = 6, hidden: int = 12, seed: int = 7):
        self.d_in = d_in
        self.hidden = hidden
        self.w1_size = hidden * d_in
        self.b1_off = self.w1_size
        self.w2_off = self.b1_off + hidden
        self.b2_off = self.w2_off + hidden
        self.size = self.b2_off + 1
        rng = random.Random(seed)
        theta = [0.0] * self.size
        for j in range(hidden):
            for k in range(d_in):
                theta[j * d_in + k] = rng.gauss(0.0, 0.3)
        for j in range(hidden):
            theta[self.b1_off + j] = 0.0
        for j in range(hidden):
            theta[self.w2_off + j] = rng.gauss(0.0, 0.3)
        theta[self.b2_off] = 0.0
        self.theta0 = theta

    def init_params(self) -> list[float]:
        return list(self.theta0)

    def forward(self, theta: Sequence[float], x: Sequence[float]
                ) -> tuple[float, list[float]]:
        hidden_pre = [0.0] * self.hidden
        hidden_act = [0.0] * self.hidden
        for j in range(self.hidden):
            acc = theta[self.b1_off + j]
            base = j * self.d_in
            for k in range(self.d_in):
                acc += theta[base + k] * x[k]
            hidden_pre[j] = acc
            hidden_act[j] = math.tanh(acc)
        pred = theta[self.b2_off]
        for j in range(self.hidden):
            pred += theta[self.w2_off + j] * hidden_act[j]
        return pred, hidden_act

    def microbatch(self, theta: Sequence[float], x_batch: Sequence[Sequence[float]],
                   y_batch: Sequence[float]) -> tuple[float, list[float], int]:
        """Return ``(loss_sum, grad_sum_flat, n_samples)`` with sum semantics."""
        grad = [0.0] * self.size
        loss_sum = 0.0
        n = len(x_batch)
        for x, target in zip(x_batch, y_batch):
            pred, hidden_act = self.forward(theta, x)
            error = pred - target
            loss_sum += 0.5 * error * error
            d_pred = error  # gradient of 0.5*(pred-target)^2 w.r.t. pred
            for j in range(self.hidden):
                grad[self.w2_off + j] += d_pred * hidden_act[j]
            grad[self.b2_off] += d_pred
            for j in range(self.hidden):
                d_hidden = d_pred * theta[self.w2_off + j]
                d_pre = d_hidden * (1.0 - hidden_act[j] ** 2)
                grad[self.b1_off + j] += d_pre
                base = j * self.d_in
                for k in range(self.d_in):
                    grad[base + k] += d_pre * x[k]
        return loss_sum, grad, n

    def loss_mean(self, theta: Sequence[float], x_rows: Sequence[Sequence[float]],
                  y_rows: Sequence[float]) -> float:
        total = 0.0
        for x, y in zip(x_rows, y_rows):
            pred, _ = self.forward(theta, x)
            error = pred - y
            total += 0.5 * error * error
        return total / max(1, len(x_rows))

    def finite_difference_grad(self, theta: Sequence[float], x: Sequence[float],
                               y: float, eps: float = 1e-6) -> list[float]:
        """Central-difference gradient of 0.5*(pred-y)^2 (test oracle)."""
        grad = [0.0] * self.size
        base = list(theta)
        for i in range(self.size):
            plus = list(base)
            minus = list(base)
            plus[i] += eps
            minus[i] -= eps
            pred_p, _ = self.forward(plus, x)
            pred_m, _ = self.forward(minus, x)
            loss_p = 0.5 * (pred_p - y) ** 2
            loss_m = 0.5 * (pred_m - y) ** 2
            grad[i] = (loss_p - loss_m) / (2 * eps)
        return grad


def synthetic_gradients(seed: int, step: int, n: int,
                        scale: float = 0.1) -> list[float]:
    """Deterministic bounded gradient vector for one optimizer step."""
    inv_2_64 = 1.0 / (1 << 64)
    return [
        (counter_word(seed, step, i) * inv_2_64 - 0.5) * (2.0 * scale)
        for i in range(n)
    ]


def fixed_gradient_stream(seed: int, n: int, scale: float = 0.1) -> list[float]:
    """A single fixed gradient vector reused by throughput benchmarks."""
    rng = random.Random(seed)
    return [rng.gauss(0.0, scale) for _ in range(n)]
