from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import torch

from .data import TaskData


@dataclass(frozen=True)
class ShardSpec:
    task_name: str
    shard_id: int
    indices: torch.Tensor

    @property
    def size(self) -> int:
        return int(self.indices.numel())


@dataclass
class ShardJob:
    job_id: str
    task: TaskData
    shard: ShardSpec
    scale: float

    def valid_count(self) -> int:
        return int(self.task.valid_mask().index_select(0, self.shard.indices).sum().item())


def partition_sizes(
    num_samples: int,
    num_shards: int = 1,
    *,
    sizes: Sequence[int] | None = None,
    mode: str = "balanced",
    imbalance_ratio: float = 4.0,
) -> list[int]:
    if num_samples < 0:
        raise ValueError("num_samples must be non-negative")
    if sizes is not None:
        explicit = [int(value) for value in sizes]
        if any(value < 0 for value in explicit):
            raise ValueError("shard sizes must be non-negative")
        if sum(explicit) != num_samples:
            raise ValueError("explicit shard sizes must sum to num_samples")
        return explicit
    if num_shards < 1:
        raise ValueError("num_shards must be at least 1")
    if mode not in {"balanced", "uneven"}:
        raise ValueError("mode must be 'balanced' or 'uneven'")

    count = int(num_shards)
    if mode == "balanced":
        base, remainder = divmod(num_samples, count)
        return [base + 1] * remainder + [base] * (count - remainder)

    if num_samples < count:
        return [1] * num_samples + [0] * (count - num_samples)

    weights = torch.tensor(
        [
            imbalance_ratio ** ((count - 1 - index) / max(1, count - 1))
            for index in range(count)
        ],
        dtype=torch.float64,
    )
    extra = num_samples - count
    quotas = extra * weights / weights.sum()
    floors = [int(value.floor().item()) for value in quotas]
    remainder = extra - sum(floors)
    fractions = sorted(
        range(count),
        key=lambda index: float(quotas[index] - floors[index]),
        reverse=True,
    )
    for index in fractions[:remainder]:
        floors[index] += 1
    return [1 + value for value in floors]


def build_task_shards(
    task: TaskData,
    num_shards: int = 1,
    *,
    sizes: Sequence[int] | None = None,
    mode: str = "balanced",
    imbalance_ratio: float = 4.0,
) -> list[ShardSpec]:
    parts = partition_sizes(
        task.num_samples,
        num_shards,
        sizes=sizes,
        mode=mode,
        imbalance_ratio=imbalance_ratio,
    )
    base_indices = torch.arange(task.num_samples, dtype=torch.long)
    shards: list[ShardSpec] = []
    start = 0
    for shard_id, size in enumerate(parts):
        indices = base_indices[start : start + size]
        shards.append(ShardSpec(task.name, shard_id, indices))
        start += size
    return shards


class ShardPlan:
    def __init__(self, shards: Sequence[ShardSpec], task_names: Sequence[str]):
        self.shards = list(shards)
        self.task_names = tuple(sorted(task_names))

    @classmethod
    def from_tasks(
        cls,
        tasks: Sequence[TaskData],
        *,
        shard_counts: Mapping[str, int] | int | None = None,
        shard_sizes: Mapping[str, Sequence[int]] | None = None,
        mode: str = "balanced",
        imbalance_ratio: float = 4.0,
    ) -> "ShardPlan":
        by_name = {task.name: task for task in tasks}
        if len(by_name) != len(tasks):
            raise ValueError("task names must be unique")
        if isinstance(shard_counts, Mapping):
            missing = set(shard_counts) - set(by_name)
            if missing:
                raise ValueError(f"shard_counts references unknown tasks: {sorted(missing)}")
        if shard_sizes is not None:
            missing = set(shard_sizes) - set(by_name)
            if missing:
                raise ValueError(f"shard_sizes references unknown tasks: {sorted(missing)}")

        all_shards: list[ShardSpec] = []
        for name in sorted(by_name):
            task = by_name[name]
            count = shard_counts.get(name, 1) if isinstance(shard_counts, Mapping) else (shard_counts or 1)
            sizes = shard_sizes.get(name) if shard_sizes is not None else None
            all_shards.extend(
                build_task_shards(
                    task,
                    count,
                    sizes=sizes,
                    mode=mode,
                    imbalance_ratio=imbalance_ratio,
                )
            )
        return cls(all_shards, sorted(by_name))

    def indices_for_policy(self, policy: str = "canonical", seed: int = 0) -> list[int]:
        if policy == "canonical":
            return list(range(len(self.shards)))
        if policy == "round_robin":
            groups: dict[str, list[int]] = {name: [] for name in self.task_names}
            for index, shard in enumerate(self.shards):
                groups[shard.task_name].append(index)
            progress = {name: 0 for name in self.task_names}
            order: list[int] = []
            while True:
                progressed = False
                for name in self.task_names:
                    position = progress[name]
                    group = groups[name]
                    if position < len(group):
                        order.append(group[position])
                        progress[name] += 1
                        progressed = True
                if not progressed:
                    break
            return order
        if policy == "random":
            generator = torch.Generator().manual_seed(seed)
            return torch.randperm(len(self.shards), generator=generator).tolist()
        raise ValueError(f"unknown execution policy: {policy}")

    def coordination_storage_bytes(self) -> int:
        seen_storage: set[int] = set()
        total = 0
        for shard in self.shards:
            storage = shard.indices.untyped_storage()
            pointer = storage.data_ptr()
            if pointer not in seen_storage:
                seen_storage.add(pointer)
                total += int(storage.nbytes())
        return total
