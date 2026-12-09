from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Sequence

import torch

from .config import AccumulationMode, ExecutionMode, TrainerConfig
from .data import TaskData
from .engine import (
    JobReport,
    ParallelShardRunner,
    WindowResult,
    run_parallel_window,
    run_serial_window,
)
from .fairness import FairnessTracker
from .memory import MemoryReport, measure_memory
from .model import MultiTaskModel
from .sharding import ShardJob, ShardPlan


@dataclass
class TaskStepReport:
    name: str
    loss: float
    valid_count: int
    total_count: int
    active: bool
    coefficient: float
    gradient_norm: float


@dataclass
class StepReport:
    step: int
    window_id: int
    total_loss: float
    tasks: dict[str, TaskStepReport]
    jobs: list[JobReport]
    merged_gradient_norm: float
    memory: MemoryReport | None = None


class MultiTaskTrainer:
    def __init__(
        self,
        model: MultiTaskModel,
        optimizer: torch.optim.Optimizer | None = None,
        config: TrainerConfig | None = None,
    ) -> None:
        self.config = config or TrainerConfig()
        self.model = model.to(device=self.config.device, dtype=self.config.torch_dtype)
        if optimizer is None:
            optimizer = torch.optim.SGD(
                self.model.parameters(),
                lr=self.config.lr,
                momentum=self.config.momentum,
                weight_decay=self.config.weight_decay,
            )
        self.optimizer = optimizer
        self.tracker = FairnessTracker(self.model.task_names, self.config)
        self.step_count = 0
        self.last_report: StepReport | None = None
        self._runner: ParallelShardRunner | None = None

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()
            self._runner = None

    def __enter__(self) -> "MultiTaskTrainer":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def memory_report(self, plan: ShardPlan | None = None) -> MemoryReport:
        return measure_memory(self.model, plan)

    def _prepare_tasks(self, tasks: Sequence[TaskData]) -> list[TaskData]:
        if len(tasks) != len({task.name for task in tasks}):
            raise ValueError("task names must be unique")
        model_names = set(self.model.task_names)
        task_names = {task.name for task in tasks}
        unknown = task_names - model_names
        if unknown:
            raise ValueError(f"tasks without model heads: {sorted(unknown)}")
        if task_names != model_names:
            missing = sorted(model_names - task_names)
            raise ValueError(f"trainer requires every registered task; missing {missing}")
        return [
            task.to_device_dtype(self.config.device, self.config.torch_dtype)
            for task in tasks
        ]

    def _make_jobs(
        self,
        tasks: Sequence[TaskData],
        plan: ShardPlan,
        selected_indices: Sequence[int],
        coefficients: dict[str, float],
    ) -> list[ShardJob]:
        by_name = {task.name: task for task in tasks}
        selected_shards = [plan.shards[index] for index in selected_indices]
        valid_totals: dict[str, int] = {name: 0 for name in plan.task_names}
        for shard in selected_shards:
            task = by_name[shard.task_name]
            valid_count = int(
                task.valid_mask().index_select(0, shard.indices).sum().item()
            )
            valid_totals[shard.task_name] += valid_count

        jobs: list[ShardJob] = []
        job_count = len(selected_shards)
        for shard in selected_shards:
            task = by_name[shard.task_name]
            valid_count = int(
                task.valid_mask().index_select(0, shard.indices).sum().item()
            )
            coefficient = coefficients[shard.task_name]
            if self.config.accumulation_mode == AccumulationMode.SAMPLE_WEIGHTED:
                denominator = valid_totals[shard.task_name]
                scale = (
                    coefficient * valid_count / denominator
                    if denominator > 0
                    else 0.0
                )
            else:
                scale = coefficient / max(job_count, 1)
            jobs.append(
                ShardJob(
                    job_id=f"{shard.task_name}#{shard.shard_id}",
                    task=task,
                    shard=shard,
                    scale=float(scale),
                )
            )
        return jobs

    def _run_window(self, jobs: Sequence[ShardJob], window_id: int) -> WindowResult:
        if (
            self.config.execution == ExecutionMode.SERIAL
            or self.config.workers <= 1
        ):
            return run_serial_window(
                self.model,
                self.optimizer,
                jobs,
                window_id=window_id,
                torch_threads=self.config.torch_threads,
            )
        if self._runner is None:
            self._runner = ParallelShardRunner(
                workers=self.config.workers,
                torch_threads=self.config.torch_threads or 1,
            )
        return run_parallel_window(
            self.model,
            self.optimizer,
            jobs,
            self._runner,
            window_id=window_id,
        )

    def _aggregate_report(
        self,
        window: WindowResult,
        tasks: Sequence[TaskData],
        coefficients: dict[str, float],
        plan: ShardPlan,
        *,
        window_id: int,
    ) -> StepReport:
        task_reports: dict[str, TaskStepReport] = {}
        for name in self.model.task_names:
            reports = [report for report in window.job_reports if report.task_name == name]
            valid_count = sum(report.valid_count for report in reports)
            total_count = sum(report.total_count for report in reports)
            if valid_count > 0:
                task_loss = (
                    sum(report.loss * report.valid_count for report in reports)
                    / valid_count
                )
            else:
                task_loss = 0.0
            gradient_norm = max((report.gradient_norm for report in reports), default=0.0)
            task_reports[name] = TaskStepReport(
                name=name,
                loss=float(task_loss),
                valid_count=valid_count,
                total_count=total_count,
                active=valid_count > 0,
                coefficient=float(coefficients[name]),
                gradient_norm=float(gradient_norm),
            )
        return StepReport(
            step=self.step_count,
            window_id=window_id,
            total_loss=float(window.total_loss),
            tasks=task_reports,
            jobs=list(window.job_reports),
            merged_gradient_norm=float(window.merged_gradient_norm),
            memory=self.memory_report(plan),
        )

    def train_epoch(
        self,
        tasks: Sequence[TaskData],
        *,
        plan: ShardPlan | None = None,
        accumulation_steps: int | None = None,
        order_policy: str = "canonical",
    ) -> list[StepReport]:
        prepared = self._prepare_tasks(tasks)
        if plan is None:
            plan = ShardPlan.from_tasks(prepared)
        order = plan.indices_for_policy(order_policy, seed=self.config.seed)
        if accumulation_steps is None or accumulation_steps <= 0:
            chunks = [order]
        else:
            chunks = [
                order[index : index + accumulation_steps]
                for index in range(0, len(order), accumulation_steps)
            ]

        reports: list[StepReport] = []
        for window_id, chunk in enumerate(chunks):
            coefficients = self.tracker.coefficients(
                {task.name: task.task_weight for task in prepared}
            )
            jobs = self._make_jobs(prepared, plan, chunk, coefficients)
            window = self._run_window(jobs, window_id)
            report = self._aggregate_report(
                window,
                prepared,
                coefficients,
                plan,
                window_id=window_id,
            )
            self.tracker.observe(report.tasks)
            self.step_count += 1
            self.last_report = report
            reports.append(report)
        return reports

    def train_step(
        self,
        tasks: Sequence[TaskData],
        *,
        plan: ShardPlan | None = None,
        order_policy: str = "canonical",
    ) -> StepReport:
        return self.train_epoch(
            tasks,
            plan=plan,
            accumulation_steps=None,
            order_policy=order_policy,
        )[0]


class SerialMultiTaskTrainer(MultiTaskTrainer):
    def __init__(
        self,
        model: MultiTaskModel,
        optimizer: torch.optim.Optimizer | None = None,
        config: TrainerConfig | None = None,
        *,
        torch_threads: int = 1,
    ) -> None:
        base = config or TrainerConfig()
        trainer_config = replace(
            base,
            execution=ExecutionMode.SERIAL,
            workers=1,
            torch_threads=torch_threads,
        )
        super().__init__(model, optimizer, trainer_config)


class ParallelMultiTaskTrainer(MultiTaskTrainer):
    def __init__(
        self,
        model: MultiTaskModel,
        optimizer: torch.optim.Optimizer | None = None,
        config: TrainerConfig | None = None,
        *,
        workers: int = 4,
        torch_threads: int = 1,
    ) -> None:
        base = config or TrainerConfig()
        trainer_config = replace(
            base,
            execution=ExecutionMode.THREAD_PARALLEL,
            workers=workers,
            torch_threads=torch_threads,
        )
        super().__init__(model, optimizer, trainer_config)
