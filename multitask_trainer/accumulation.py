from __future__ import annotations

import torch
from torch import nn


class GradientAccumulator:
    """Accumulate micro-batch losses and step every ``accumulation_steps`` calls."""

    def __init__(
        self,
        model: nn.Module,
        optimizer: torch.optim.Optimizer,
        accumulation_steps: int = 4,
    ) -> None:
        if accumulation_steps < 1:
            raise ValueError("accumulation_steps must be at least 1")
        self.model = model
        self.optimizer = optimizer
        self.accumulation_steps = int(accumulation_steps)
        self.pending_microbatches = 0
        self.completed_updates = 0

    def accumulate(self, loss: torch.Tensor, scale: float | None = None) -> bool:
        if scale is None:
            scale = 1.0 / self.accumulation_steps
        (loss * float(scale)).backward()
        self.pending_microbatches += 1
        if self.pending_microbatches >= self.accumulation_steps:
            self.step()
            return True
        return False

    def accumulate_gradients(
        self,
        gradients: list[torch.Tensor | None],
        scale: float = 1.0,
    ) -> None:
        parameters = list(self.model.parameters())
        if len(gradients) != len(parameters):
            raise ValueError("gradient list length does not match model parameters")
        for parameter, gradient in zip(parameters, gradients):
            if gradient is None:
                continue
            scaled = gradient.detach() * float(scale)
            if parameter.grad is None:
                parameter.grad = scaled.clone()
            else:
                parameter.grad.add_(scaled)
        self.pending_microbatches += 1
        if self.pending_microbatches >= self.accumulation_steps:
            self.step()

    def step(self) -> None:
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        self.pending_microbatches = 0
        self.completed_updates += 1

    def flush(self) -> int:
        if self.pending_microbatches > 0:
            self.step()
        return self.completed_updates
