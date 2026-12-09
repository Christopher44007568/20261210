from __future__ import annotations

from collections.abc import Sequence

import torch
from torch import nn


class Backbone(nn.Module):
    def __init__(
        self,
        input_dim: int,
        hidden_sizes: Sequence[int] = (128, 128),
        activation: str = "tanh",
    ) -> None:
        super().__init__()
        if not hidden_sizes:
            raise ValueError("hidden_sizes must contain at least one layer")
        activation_modules = {
            "tanh": nn.Tanh,
            "relu": nn.ReLU,
            "gelu": nn.GELU,
        }
        if activation not in activation_modules:
            raise ValueError(f"unsupported activation: {activation}")

        layers: list[nn.Module] = []
        previous = input_dim
        for hidden_size in hidden_sizes:
            layers.append(nn.Linear(previous, hidden_size))
            layers.append(activation_modules[activation]())
            previous = hidden_size
        self.network = nn.Sequential(*layers)
        self.output_dim = previous

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return self.network(features)


class TaskHead(nn.Module):
    def __init__(self, input_dim: int, output_dim: int = 1) -> None:
        super().__init__()
        self.linear = nn.Linear(input_dim, output_dim)

    def forward(self, hidden: torch.Tensor) -> torch.Tensor:
        return self.linear(hidden)


class MultiTaskModel(nn.Module):
    def __init__(
        self,
        task_names: Sequence[str],
        input_dim: int,
        hidden_sizes: Sequence[int] = (128, 128),
        output_dim: int = 1,
        activation: str = "tanh",
    ) -> None:
        super().__init__()
        names = tuple(sorted(task_names))
        if not names:
            raise ValueError("at least one task is required")
        if len(set(names)) != len(names):
            raise ValueError("task names must be unique")
        self.task_names = names
        self.backbone = Backbone(input_dim, hidden_sizes, activation)
        self.heads = nn.ModuleList(
            [TaskHead(self.backbone.output_dim, output_dim) for _ in names]
        )
        self._task_index = {name: index for index, name in enumerate(names)}

    def task_index(self, task_name: str) -> int:
        try:
            return self._task_index[task_name]
        except KeyError as exc:
            raise KeyError(f"model has no task head {task_name!r}") from exc

    def forward_task(self, task_name: str, features: torch.Tensor) -> torch.Tensor:
        return self.heads[self.task_index(task_name)](self.backbone(features))

    def backbone_parameters(self):
        return self.backbone.parameters()

    def task_parameters(self, task_name: str):
        return self.heads[self.task_index(task_name)].parameters()

    def parameter_count(self) -> int:
        return sum(int(parameter.numel()) for parameter in self.parameters())

    def parameter_bytes(self) -> int:
        return sum(int(parameter.numel()) * parameter.element_size() for parameter in self.parameters())
