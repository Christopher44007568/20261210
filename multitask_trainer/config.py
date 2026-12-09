from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ExecutionMode(str, Enum):
    SERIAL = "serial"
    THREAD_PARALLEL = "thread_parallel"


class AccumulationMode(str, Enum):
    SAMPLE_WEIGHTED = "sample_weighted"
    MICROBATCH_EQUAL = "microbatch_equal"


class FairnessMode(str, Enum):
    EQUAL = "equal"
    BOUNDED_EMA = "bounded_ema"


@dataclass(frozen=True)
class TrainerConfig:
    lr: float = 1.0e-3
    weight_decay: float = 0.0
    momentum: float = 0.0
    execution: ExecutionMode = ExecutionMode.SERIAL
    workers: int = 4
    torch_threads: int | None = 1
    dtype: str = "float64"
    device: str = "cpu"
    accumulation_mode: AccumulationMode = AccumulationMode.SAMPLE_WEIGHTED
    fairness: FairnessMode = FairnessMode.BOUNDED_EMA
    fairness_ema: float = 0.15
    fairness_min_factor: float = 0.5
    fairness_max_factor: float = 2.0
    seed: int = 0

    def __post_init__(self) -> None:
        if self.lr <= 0.0:
            raise ValueError("lr must be positive")
        if self.weight_decay < 0.0:
            raise ValueError("weight_decay must be non-negative")
        if not 0.0 <= self.momentum < 1.0:
            raise ValueError("momentum must be in [0, 1)")
        if self.workers < 1:
            raise ValueError("workers must be at least 1")
        if self.torch_threads is not None and self.torch_threads < 1:
            raise ValueError("torch_threads must be at least 1")
        if self.fairness_ema <= 0.0 or self.fairness_ema > 1.0:
            raise ValueError("fairness_ema must be in (0, 1]")
        if self.fairness_min_factor <= 0.0:
            raise ValueError("fairness_min_factor must be positive")
        if self.fairness_max_factor < self.fairness_min_factor:
            raise ValueError("fairness_max_factor must be >= fairness_min_factor")

    @property
    def torch_dtype(self):
        import torch

        return getattr(torch, self.dtype)
