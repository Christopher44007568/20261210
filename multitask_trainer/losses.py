from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn.functional as F

from .data import TaskBatch, TaskData


@dataclass
class LossOutput:
    loss: torch.Tensor
    valid_count: int
    total_count: int


def masked_mse(
    prediction: torch.Tensor,
    target: torch.Tensor,
    mask: torch.Tensor,
    sample_weights: torch.Tensor | None = None,
) -> LossOutput:
    valid = mask.to(dtype=torch.bool)
    total_count = int(valid.numel())
    valid_count = int(valid.sum().item())
    if valid_count == 0:
        return LossOutput(prediction.sum() * 0.0, 0, total_count)

    squared_error = (prediction - target) ** 2
    if squared_error.ndim > 1:
        row_loss = squared_error.mean(dim=-1)
    else:
        row_loss = squared_error

    weight = valid.to(dtype=prediction.dtype)
    if sample_weights is not None:
        weight = weight * sample_weights.to(dtype=prediction.dtype)
    denominator = weight.sum()
    loss = (row_loss * weight).sum() / denominator
    return LossOutput(loss, valid_count, total_count)


def masked_cross_entropy(
    logits: torch.Tensor,
    targets: torch.Tensor,
    mask: torch.Tensor,
    *,
    ignore_index: int = -100,
) -> LossOutput:
    valid = mask.to(dtype=torch.bool)
    total_count = int(valid.numel())
    valid_count = int(valid.sum().item())
    if valid_count == 0:
        return LossOutput(logits.sum() * 0.0, 0, total_count)

    safe_targets = targets.to(dtype=torch.long)
    if safe_targets.ndim == 2 and safe_targets.shape[-1] == 1:
        safe_targets = safe_targets.squeeze(-1)
    safe_targets = safe_targets.clone()
    safe_targets[~valid] = ignore_index
    total_loss = F.cross_entropy(
        logits,
        safe_targets,
        ignore_index=ignore_index,
        reduction="sum",
    )
    return LossOutput(total_loss / valid_count, valid_count, total_count)


def compute_task_loss(model: torch.nn.Module, task: TaskData, batch: TaskBatch) -> LossOutput:
    if batch.labels is None:
        zero = next(model.parameters()).sum() * 0.0
        return LossOutput(zero, 0, batch.mask.numel())
    prediction = model.forward_task(task.name, batch.features)
    if task.loss_kind == "ce":
        return masked_cross_entropy(
            prediction,
            batch.labels,
            batch.mask,
            ignore_index=task.ignore_index,
        )
    target = batch.labels.to(dtype=prediction.dtype)
    if target.shape != prediction.shape:
        if (
            prediction.ndim == target.ndim + 1
            and prediction.shape[-1] == 1
            and target.shape[0] == prediction.shape[0]
        ):
            target = target.unsqueeze(-1)
        else:
            target = target.expand_as(prediction)
    return masked_mse(
        prediction,
        target,
        batch.mask,
        batch.sample_weights,
    )
