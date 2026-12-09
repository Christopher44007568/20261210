from __future__ import annotations

import argparse
import copy
import statistics
import time
from dataclasses import dataclass, field
from typing import Sequence

import torch

from .config import TrainerConfig
from .data import TaskData, make_synthetic_tasks
from .model import MultiTaskModel
from .sharding import ShardPlan
from .trainer import ParallelMultiTaskTrainer, SerialMultiTaskTrainer


@dataclass(frozen=True)
class BenchmarkConfig:
    input_dim: int = 256
    hidden_sizes: tuple[int, ...] = (512, 512, 512)
    sizes: tuple[int, ...] = (1024, 512, 256, 128, 64, 32, 16, 8)
    shards_per_task: int = 2
    workers: int = 4
    baseline_threads: int = 1
    worker_threads: int = 1
    warmup: int = 5
    repeats: int = 15
    lr: float = 1.0e-3
    missing_rate: float = 0.05
    seed: int = 20261210


@dataclass
class BenchmarkReport:
    speedup_median: float
    speedup_min: float
    serial_median_ms: float
    parallel_median_ms: float
    serial_min_ms: float
    parallel_min_ms: float
    serial_samples_per_second: float
    parallel_samples_per_second: float
    valid_samples: int
    workers: int
    baseline_threads: int
    worker_threads: int
    parameter_elements: int
    memory_element_ratio: float
    memory_byte_ratio: float
    memory_passes: bool
    threshold: float
    passed: bool
    serial_times_ms: list[float] = field(default_factory=list)
    parallel_times_ms: list[float] = field(default_factory=list)

    def as_dict(self) -> dict[str, float | int | bool | list[float]]:
        return self.__dict__.copy()


def build_benchmark_components(
    config: BenchmarkConfig,
) -> tuple[list[TaskData], MultiTaskModel, ShardPlan]:
    tasks = make_synthetic_tasks(
        config.sizes,
        config.input_dim,
        dtype=torch.float32,
        missing_rate=config.missing_rate,
        seed=config.seed,
    )
    model = MultiTaskModel(
        [task.name for task in tasks],
        input_dim=config.input_dim,
        hidden_sizes=config.hidden_sizes,
        output_dim=1,
    ).to(dtype=torch.float32)
    shard_counts = {task.name: config.shards_per_task for task in tasks}
    plan = ShardPlan.from_tasks(
        tasks,
        shard_counts=shard_counts,
        mode="uneven",
        imbalance_ratio=3.0,
    )
    return tasks, model, plan


def _time_trainer(
    trainer: SerialMultiTaskTrainer | ParallelMultiTaskTrainer,
    tasks: Sequence[TaskData],
    plan: ShardPlan,
    *,
    warmup: int,
    repeats: int,
) -> tuple[float, float, list[float]]:
    for _ in range(warmup):
        trainer.train_step(tasks, plan=plan)
    times: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        trainer.train_step(tasks, plan=plan)
        times.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(times), min(times), times


def run_benchmark(
    config: BenchmarkConfig | None = None,
    *,
    threshold: float = 1.6,
) -> BenchmarkReport:
    config = config or BenchmarkConfig()
    tasks, serial_model, plan = build_benchmark_components(config)
    parallel_model = copy.deepcopy(serial_model)

    serial_optimizer = torch.optim.SGD(serial_model.parameters(), lr=config.lr)
    parallel_optimizer = torch.optim.SGD(parallel_model.parameters(), lr=config.lr)
    serial_trainer = SerialMultiTaskTrainer(
        serial_model,
        serial_optimizer,
        TrainerConfig(lr=config.lr, dtype="float32"),
        torch_threads=config.baseline_threads,
    )
    parallel_trainer = ParallelMultiTaskTrainer(
        parallel_model,
        parallel_optimizer,
        TrainerConfig(lr=config.lr, dtype="float32"),
        workers=config.workers,
        torch_threads=config.worker_threads,
    )

    serial_median, serial_min, serial_times = _time_trainer(
        serial_trainer, tasks, plan, warmup=config.warmup, repeats=config.repeats
    )
    parallel_median, parallel_min, parallel_times = _time_trainer(
        parallel_trainer, tasks, plan, warmup=config.warmup, repeats=config.repeats
    )
    memory = parallel_trainer.memory_report(plan)
    parallel_trainer.close()

    valid_samples = sum(int(task.valid_indices().numel()) for task in tasks)
    speedup_median = serial_median / parallel_median
    speedup_min = serial_min / parallel_min
    passed = speedup_median >= threshold and memory.passes
    return BenchmarkReport(
        speedup_median=speedup_median,
        speedup_min=speedup_min,
        serial_median_ms=serial_median,
        parallel_median_ms=parallel_median,
        serial_min_ms=serial_min,
        parallel_min_ms=parallel_min,
        serial_samples_per_second=valid_samples / (serial_median / 1000.0),
        parallel_samples_per_second=valid_samples / (parallel_median / 1000.0),
        valid_samples=valid_samples,
        workers=config.workers,
        baseline_threads=config.baseline_threads,
        worker_threads=config.worker_threads,
        parameter_elements=parallel_model.parameter_count(),
        memory_element_ratio=memory.element_ratio,
        memory_byte_ratio=memory.byte_ratio,
        memory_passes=memory.passes,
        threshold=threshold,
        passed=passed,
        serial_times_ms=serial_times,
        parallel_times_ms=parallel_times,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-task trainer throughput gate")
    parser.add_argument("--workers", type=int, default=BenchmarkConfig.workers)
    parser.add_argument("--baseline-threads", type=int, default=BenchmarkConfig.baseline_threads)
    parser.add_argument("--worker-threads", type=int, default=BenchmarkConfig.worker_threads)
    parser.add_argument("--warmup", type=int, default=BenchmarkConfig.warmup)
    parser.add_argument("--repeats", type=int, default=BenchmarkConfig.repeats)
    parser.add_argument("--threshold", type=float, default=1.6)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    config = BenchmarkConfig(
        workers=args.workers,
        baseline_threads=args.baseline_threads,
        worker_threads=args.worker_threads,
        warmup=args.warmup,
        repeats=args.repeats,
    )
    report = run_benchmark(config, threshold=args.threshold)
    if args.json:
        import json

        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print("Multi-task shard throughput benchmark")
        print(f"  valid samples: {report.valid_samples}")
        print(
            f"  serial worker: median {report.serial_median_ms:.3f} ms "
            f"(min {report.serial_min_ms:.3f} ms, "
            f"{report.serial_samples_per_second:.1f} samples/s, "
            f"{report.baseline_threads} torch thread)"
        )
        print(
            f"  parallel shards W={report.workers}: median {report.parallel_median_ms:.3f} ms "
            f"(min {report.parallel_min_ms:.3f} ms, "
            f"{report.parallel_samples_per_second:.1f} samples/s, "
            f"{report.worker_threads} torch thread/worker)"
        )
        print(
            f"  speedup: median {report.speedup_median:.3f}x "
            f"(best-min ratio {report.speedup_min:.3f}x); gate >= {report.threshold:.2f}x"
        )
        print(
            f"  cross-task memory ratio: elements {report.memory_element_ratio:.4f}, "
            f"bytes {report.memory_byte_ratio:.4f}, limit 0.20; pass={report.memory_passes}"
        )
        print("  RESULT:", "PASS" if report.passed else "FAIL")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
