from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

import torch


@dataclass
class TaskBatch:
    task_name: str
    features: torch.Tensor
    labels: torch.Tensor | None
    mask: torch.Tensor
    sample_weights: torch.Tensor | None
    indices: torch.Tensor | None = None

    @property
    def valid_count(self) -> int:
        return int(self.mask.sum().item())


@dataclass
class TaskData:
    name: str
    features: torch.Tensor
    labels: torch.Tensor | None = None
    mask: torch.Tensor | None = None
    task_weight: float = 1.0
    loss_kind: str = "mse"
    ignore_index: int = -100
    sample_weights: torch.Tensor | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("task name must be a non-empty string")
        if self.features.ndim != 2:
            raise ValueError("features must have shape [num_samples, input_dim]")
        if self.task_weight <= 0.0:
            raise ValueError("task_weight must be positive")
        if self.loss_kind not in {"mse", "ce"}:
            raise ValueError("loss_kind must be 'mse' or 'ce'")
        n = self.features.shape[0]
        if self.labels is not None and self.labels.shape[0] != n:
            raise ValueError("labels and features must have the same number of rows")
        if self.mask is not None and self.mask.shape != (n,):
            raise ValueError("mask must have shape [num_samples]")
        if self.sample_weights is not None and self.sample_weights.shape != (n,):
            raise ValueError("sample_weights must have shape [num_samples]")

    @classmethod
    def from_rows(
        cls,
        name: str,
        features: Sequence[Sequence[float]],
        labels: Sequence[Any] | None = None,
        *,
        task_weight: float = 1.0,
        loss_kind: str = "mse",
        dtype: torch.dtype = torch.float64,
    ) -> "TaskData":
        feature_tensor = torch.as_tensor(features, dtype=dtype)
        if labels is None:
            return cls(
                name=name,
                features=feature_tensor,
                labels=None,
                mask=torch.zeros(feature_tensor.shape[0], dtype=torch.bool),
                task_weight=task_weight,
                loss_kind=loss_kind,
            )

        mask_values: list[bool] = []
        safe_labels: list[Any] = []
        for value in labels:
            if value is None:
                mask_values.append(False)
                safe_labels.append(0 if loss_kind == "ce" else 0.0)
            elif isinstance(value, float) and math.isnan(value):
                mask_values.append(False)
                safe_labels.append(0 if loss_kind == "ce" else 0.0)
            else:
                mask_values.append(True)
                safe_labels.append(value)

        label_dtype = torch.long if loss_kind == "ce" else dtype
        label_tensor = torch.as_tensor(safe_labels, dtype=label_dtype)
        mask_tensor = torch.tensor(mask_values, dtype=torch.bool)
        return cls(
            name=name,
            features=feature_tensor,
            labels=label_tensor,
            mask=mask_tensor,
            task_weight=task_weight,
            loss_kind=loss_kind,
        )

    @property
    def num_samples(self) -> int:
        return int(self.features.shape[0])

    def valid_mask(self) -> torch.Tensor:
        n = self.num_samples
        if self.mask is not None:
            mask = self.mask.to(dtype=torch.bool)
        elif self.labels is None:
            mask = torch.zeros(n, dtype=torch.bool, device=self.features.device)
        else:
            labels = self.labels
            if labels.is_floating_point():
                mask = (
                    torch.isfinite(labels).all(dim=-1)
                    if labels.ndim == 2
                    else torch.isfinite(labels)
                )
            else:
                mask = torch.ones(n, dtype=torch.bool, device=labels.device)
                if self.loss_kind == "ce":
                    mask = mask & (labels != self.ignore_index)
        if mask.shape != (n,):
            raise ValueError(f"invalid validity mask shape for task {self.name}")
        return mask

    def valid_indices(self) -> torch.Tensor:
        return torch.nonzero(self.valid_mask(), as_tuple=False).flatten()

    def batch(
        self,
        indices: torch.Tensor | Sequence[int],
        *,
        device: str | torch.device | None = None,
        dtype: torch.dtype | None = None,
    ) -> TaskBatch:
        index_tensor = torch.as_tensor(indices, dtype=torch.long, device=self.features.device)
        features = self.features.index_select(0, index_tensor)
        labels = None if self.labels is None else self.labels.index_select(0, index_tensor)
        mask = self.valid_mask().index_select(0, index_tensor)
        weights = (
            None
            if self.sample_weights is None
            else self.sample_weights.index_select(0, index_tensor)
        )
        if dtype is not None and features.is_floating_point():
            features = features.to(dtype=dtype)
        if dtype is not None and labels is not None and labels.is_floating_point():
            labels = labels.to(dtype=dtype)
        if device is not None:
            features = features.to(device=device)
            if labels is not None:
                labels = labels.to(device=device)
            mask = mask.to(device=device)
            if weights is not None:
                weights = weights.to(device=device)
        return TaskBatch(
            task_name=self.name,
            features=features,
            labels=labels,
            mask=mask,
            sample_weights=weights,
            indices=index_tensor,
        )

    def to_device_dtype(
        self,
        device: str | torch.device,
        dtype: torch.dtype,
    ) -> "TaskData":
        features = self.features.to(device=device, dtype=dtype)
        labels = None
        if self.labels is not None:
            labels = self.labels.to(device=device)
            if self.labels.is_floating_point():
                labels = labels.to(dtype=dtype)
        mask = None if self.mask is None else self.mask.to(device=device)
        weights = None if self.sample_weights is None else self.sample_weights.to(device=device)
        return TaskData(
            name=self.name,
            features=features,
            labels=labels,
            mask=mask,
            task_weight=self.task_weight,
            loss_kind=self.loss_kind,
            ignore_index=self.ignore_index,
            sample_weights=weights,
        )


def make_synthetic_tasks(
    sizes: Sequence[int],
    input_dim: int = 256,
    output_dim: int = 1,
    *,
    dtype: torch.dtype = torch.float64,
    missing_rate: float = 0.0,
    seed: int = 0,
    high_loss_task: int | None = None,
    high_loss_scale: float = 100.0,
) -> list[TaskData]:
    generator = torch.Generator().manual_seed(seed)
    tasks: list[TaskData] = []
    for task_index, size in enumerate(sizes):
        features = torch.randn(size, input_dim, generator=generator, dtype=dtype)
        label_scale = high_loss_scale if task_index == high_loss_task else 1.0
        labels = torch.randn(size, output_dim, generator=generator, dtype=dtype) * label_scale
        mask = None
        if missing_rate > 0.0:
            mask = torch.rand(size, generator=generator) >= missing_rate
        tasks.append(
            TaskData(
                name=f"task_{task_index}",
                features=features,
                labels=labels,
                mask=mask,
                loss_kind="mse",
            )
        )
    return tasks
