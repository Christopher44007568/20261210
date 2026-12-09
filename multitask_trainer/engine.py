from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Sequence

import torch

from .losses import compute_task_loss
from .sharding import ShardJob


@dataclass
class JobReport:
    job_id: str
    task_name: str
    shard_id: int
    loss: float
    valid_count: int
    total_count: int
    scale: float
    gradient_norm: float
    elapsed_ms: float


@dataclass
class WindowResult:
    window_id: int
    total_loss: float
    merged_gradient_norm: float
    job_reports: list[JobReport]


def model_parameters(model: torch.nn.Module) -> list[torch.Tensor]:
    return list(model.parameters())


def gradient_norm(gradients: Sequence[torch.Tensor | None]) -> float:
    total_squared = 0.0
    for gradient in gradients:
        if gradient is not None:
            total_squared += float(gradient.detach().float().pow(2).sum().item())
    return math.sqrt(total_squared)


def compute_job_gradients(
    model: torch.nn.Module,
    job: ShardJob,
) -> tuple[float, int, int, float, list[torch.Tensor | None]]:
    parameter = next(model.parameters())
    batch = job.task.batch(
        job.shard.indices,
        device=parameter.device,
        dtype=parameter.dtype,
    )
    loss_output = compute_task_loss(model, job.task, batch)
    parameters = model_parameters(model)
    gradients = torch.autograd.grad(
        loss_output.loss,
        parameters,
        allow_unused=True,
    )
    norm = gradient_norm(gradients)
    return (
        float(loss_output.loss.detach().item()),
        loss_output.valid_count,
        loss_output.total_count,
        norm,
        list(gradients),
    )


def _merge_scaled_gradients(
    parameters: Sequence[torch.Tensor],
    gradients: Sequence[torch.Tensor | None],
    scale: float,
    accumulator: list[torch.Tensor | None],
    lock: threading.Lock | None = None,
) -> None:
    scaled = [
        None if gradient is None else gradient.detach() * float(scale)
        for gradient in gradients
    ]
    if lock is None:
        for index, (parameter, gradient) in enumerate(zip(parameters, scaled)):
            if gradient is None:
                continue
            if accumulator[index] is None:
                accumulator[index] = gradient.clone()
            else:
                accumulator[index].add_(gradient)
        return

    with lock:
        for index, gradient in enumerate(scaled):
            if gradient is None:
                continue
            if accumulator[index] is None:
                accumulator[index] = gradient.clone()
            else:
                accumulator[index].add_(gradient)


def run_serial_window(
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer,
    jobs: Sequence[ShardJob],
    *,
    window_id: int = 0,
    torch_threads: int | None = 1,
) -> WindowResult:
    if torch_threads is not None:
        torch.set_num_threads(int(torch_threads))
    optimizer.zero_grad(set_to_none=True)
    parameters = model_parameters(model)
    accumulator: list[torch.Tensor | None] = [None] * len(parameters)
    job_reports: list[JobReport] = []
    total_loss = 0.0

    for job in jobs:
        started = time.perf_counter()
        loss_value, valid_count, total_count, norm, gradients = compute_job_gradients(model, job)
        _merge_scaled_gradients(parameters, gradients, job.scale, accumulator)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        job_reports.append(
            JobReport(
                job_id=job.job_id,
                task_name=job.task.name,
                shard_id=job.shard.shard_id,
                loss=loss_value,
                valid_count=valid_count,
                total_count=total_count,
                scale=job.scale,
                gradient_norm=norm,
                elapsed_ms=elapsed_ms,
            )
        )
        total_loss += loss_value * job.scale

    for parameter, gradient in zip(parameters, accumulator):
        if gradient is not None:
            parameter.grad = gradient
    merged_norm = gradient_norm(accumulator)
    optimizer.step()
    return WindowResult(window_id, total_loss, merged_norm, job_reports)


class ParallelShardRunner:
    def __init__(self, workers: int = 4, torch_threads: int = 1) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self.workers = workers
        self.torch_threads = torch_threads
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mt-shard")
        self.lock = threading.Lock()

    def run(self, model: torch.nn.Module, jobs: Sequence[ShardJob]) -> tuple[list[JobReport], list[torch.Tensor | None]]:
        torch.set_num_threads(int(self.torch_threads))
        parameters = model_parameters(model)
        accumulator: list[torch.Tensor | None] = [None] * len(parameters)

        def worker(job: ShardJob) -> JobReport:
            started = time.perf_counter()
            loss_value, valid_count, total_count, norm, gradients = compute_job_gradients(model, job)
            _merge_scaled_gradients(parameters, gradients, job.scale, accumulator, self.lock)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return JobReport(
                job_id=job.job_id,
                task_name=job.task.name,
                shard_id=job.shard.shard_id,
                loss=loss_value,
                valid_count=valid_count,
                total_count=total_count,
                scale=job.scale,
                gradient_norm=norm,
                elapsed_ms=elapsed_ms,
            )

        job_reports = list(self.pool.map(worker, jobs))
        return job_reports, accumulator

    def close(self) -> None:
        self.pool.shutdown(wait=True)

    def __enter__(self) -> "ParallelShardRunner":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


def run_parallel_window(
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer,
    jobs: Sequence[ShardJob],
    runner: ParallelShardRunner,
    *,
    window_id: int = 0,
) -> WindowResult:
    optimizer.zero_grad(set_to_none=True)
    parameters = model_parameters(model)
    job_reports, accumulator = runner.run(model, jobs)
    for parameter, gradient in zip(parameters, accumulator):
        if gradient is not None:
            parameter.grad = gradient
    merged_norm = gradient_norm(accumulator)
    total_loss = sum(report.loss * report.scale for report in job_reports)
    optimizer.step()
    return WindowResult(window_id, total_loss, merged_norm, job_reports)
