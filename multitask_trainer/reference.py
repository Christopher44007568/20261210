from __future__ import annotations

from typing import Sequence

import torch

from .config import TrainerConfig
from .data import TaskData
from .losses import compute_task_loss
from .model import MultiTaskModel
from .sharding import ShardPlan
from .trainer import SerialMultiTaskTrainer, StepReport


def single_machine_reference_step(
    model: MultiTaskModel,
    tasks: Sequence[TaskData],
    *,
    optimizer: torch.optim.Optimizer | None = None,
    config: TrainerConfig | None = None,
    plan: ShardPlan | None = None,
) -> StepReport:
    trainer = SerialMultiTaskTrainer(model, optimizer, config)
    return trainer.train_step(tasks, plan=plan)


def independent_task_gradients(
    model: MultiTaskModel,
    tasks: Sequence[TaskData],
) -> dict[str, list[torch.Tensor]]:
    parameters = list(model.parameters())
    parameter = next(model.parameters())
    gradients_by_task: dict[str, list[torch.Tensor]] = {}
    for task in sorted(tasks, key=lambda item: item.name):
        batch = task.batch(
            torch.arange(task.num_samples, dtype=torch.long),
            device=parameter.device,
            dtype=parameter.dtype,
        )
        loss_output = compute_task_loss(model, task, batch)
        gradients = torch.autograd.grad(
            loss_output.loss,
            parameters,
            allow_unused=True,
        )
        gradients_by_task[task.name] = [
            torch.zeros_like(parameter) if gradient is None else gradient.detach().clone()
            for parameter, gradient in zip(parameters, gradients)
        ]
    return gradients_by_task


def merged_reference_gradients(
    model: MultiTaskModel,
    tasks: Sequence[TaskData],
) -> list[torch.Tensor]:
    gradients_by_task = independent_task_gradients(model, tasks)
    merged: list[torch.Tensor | None] = [None] * len(list(model.parameters()))
    for task in tasks:
        gradients = gradients_by_task[task.name]
        for index, gradient in enumerate(gradients):
            weighted = gradient * task.task_weight
            if merged[index] is None:
                merged[index] = weighted
            else:
                merged[index].add_(weighted)
    return [gradient for gradient in merged if gradient is not None]
