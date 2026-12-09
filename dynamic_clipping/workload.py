"""Synthetic sharded-gradient workloads.

The generator covers the required stress cases:

- sharded gradients (one shard is permanently *empty* -- zero elements);
- zero-norm shards (a shard that is all zeros for a phase, plus steps where
  the *global* norm is exactly zero);
- high dynamic range (magnitudes from 1e-8 to 1e4);
- bursty outliers (a run of consecutive steps where one shard is scaled by
  1e6).

Workloads are fully determined by the seed, so the reference and optimized
clippers -- and the counterfactual no-burst run -- see identical inputs.
"""

from __future__ import annotations

import math
import random
from typing import List

Shard = List[float]
Step = List[Shard]


def make_workload(
    steps: int = 120,
    num_shards: int = 8,
    shard_elements: int = 4000,
    seed: int = 20261210,
    empty_shard: int = 7,
    zero_shard: int = 2,
    zero_phase: range = range(10, 30),
    all_zero_steps: frozenset = frozenset({70, 71}),
    burst_shard: int = 3,
    burst_steps: range = range(40, 45),
    burst_factor: float = 1e6,
    min_magnitude: float = 1e-8,
    max_magnitude: float = 1e4,
) -> List[Step]:
    rng = random.Random(seed)
    log_min = math.log10(min_magnitude)
    log_max = math.log10(max_magnitude)
    workload: List[Step] = []
    for t in range(steps):
        step: Step = []
        for s in range(num_shards):
            if s == empty_shard:
                step.append([])
                continue
            if t in all_zero_steps or (s == zero_shard and t in zero_phase):
                step.append([0.0] * shard_elements)
                continue
            data = [
                (1.0 if rng.random() < 0.5 else -1.0)
                * 10.0 ** rng.uniform(log_min, log_max)
                for _ in range(shard_elements)
            ]
            if s == burst_shard and t in burst_steps:
                data = [x * burst_factor for x in data]
            step.append(data)
        workload.append(step)
    return workload


def make_counterfactual(**kwargs) -> List[Step]:
    """Same workload with the burst disabled (burst_factor = 1)."""
    kwargs["burst_factor"] = 1.0
    return make_workload(**kwargs)
