from __future__ import annotations

from dataclasses import dataclass

import torch

from .sharding import ShardPlan


@dataclass(frozen=True)
class MemoryReport:
    parameter_elements: int
    parameter_bytes: int
    canonical_gradient_elements: int
    plan_index_elements: int
    plan_storage_bytes: int
    extra_cross_task_elements: int
    element_ratio: float
    byte_ratio: float
    retained_task_gradient_copies: int = 0
    limit_ratio: float = 0.20

    @property
    def passes(self) -> bool:
        return (
            self.element_ratio <= self.limit_ratio
            and self.byte_ratio <= self.limit_ratio
            and self.retained_task_gradient_copies == 0
        )

    def as_dict(self) -> dict[str, float | int | bool]:
        return {
            "parameter_elements": self.parameter_elements,
            "parameter_bytes": self.parameter_bytes,
            "canonical_gradient_elements": self.canonical_gradient_elements,
            "plan_index_elements": self.plan_index_elements,
            "plan_storage_bytes": self.plan_storage_bytes,
            "extra_cross_task_elements": self.extra_cross_task_elements,
            "element_ratio": self.element_ratio,
            "byte_ratio": self.byte_ratio,
            "retained_task_gradient_copies": self.retained_task_gradient_copies,
            "limit_ratio": self.limit_ratio,
            "passes": self.passes,
        }


def measure_memory(
    model: torch.nn.Module,
    plan: ShardPlan | None = None,
    *,
    retained_task_gradient_copies: int = 0,
    limit_ratio: float = 0.20,
) -> MemoryReport:
    parameters = list(model.parameters())
    parameter_elements = sum(int(parameter.numel()) for parameter in parameters)
    parameter_bytes = sum(
        int(parameter.numel()) * int(parameter.element_size()) for parameter in parameters
    )
    plan_index_elements = 0
    plan_storage_bytes = 0
    if plan is not None:
        plan_index_elements = sum(int(shard.indices.numel()) for shard in plan.shards)
        plan_storage_bytes = plan.coordination_storage_bytes()

    extra_elements = plan_index_elements
    element_ratio = extra_elements / max(parameter_elements, 1)
    byte_ratio = plan_storage_bytes / max(parameter_bytes, 1)
    return MemoryReport(
        parameter_elements=parameter_elements,
        parameter_bytes=parameter_bytes,
        canonical_gradient_elements=parameter_elements,
        plan_index_elements=plan_index_elements,
        plan_storage_bytes=plan_storage_bytes,
        extra_cross_task_elements=extra_elements,
        element_ratio=element_ratio,
        byte_ratio=byte_ratio,
        retained_task_gradient_copies=retained_task_gradient_copies,
        limit_ratio=limit_ratio,
    )
