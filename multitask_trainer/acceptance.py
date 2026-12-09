from __future__ import annotations

import copy
from typing import Any

import torch

from .config import FairnessMode, TrainerConfig
from .data import make_synthetic_tasks
from .model import MultiTaskModel
from .trainer import ParallelMultiTaskTrainer, SerialMultiTaskTrainer


def max_relative_error(actual: torch.Tensor, expected: torch.Tensor, epsilon: float = 1.0e-12) -> float:
    denominator = expected.detach().abs().clamp_min(epsilon)
    return float(((actual.detach() - expected.detach()).abs() / denominator).max().item())


def parameter_max_relative_error(first: torch.nn.Module, second: torch.nn.Module) -> float:
    errors = [
        max_relative_error(left, right)
        for left, right in zip(first.parameters(), second.parameters())
    ]
    return max(errors or [0.0])


def run_acceptance() -> dict[str, Any]:
    lines: list[str] = []
    try:
        torch.manual_seed(20261210)
        tasks = make_synthetic_tasks(
            sizes=(40, 24, 12),
            input_dim=16,
            dtype=torch.float64,
            missing_rate=0.25,
            seed=11,
        )
        names = [task.name for task in tasks]
        base_model = MultiTaskModel(
            names,
            input_dim=16,
            hidden_sizes=(32, 32),
            output_dim=1,
        ).double()
        serial_model = copy.deepcopy(base_model)
        parallel_model = copy.deepcopy(base_model)
        config = TrainerConfig(lr=1.0e-2, dtype="float64", fairness=FairnessMode.EQUAL)
        serial_trainer = SerialMultiTaskTrainer(serial_model, config=config, torch_threads=1)
        parallel_trainer = ParallelMultiTaskTrainer(
            parallel_model,
            config=config,
            workers=2,
            torch_threads=1,
        )

        serial_report = serial_trainer.train_step(tasks)
        parallel_report = parallel_trainer.train_step(tasks)
        parameter_error = parameter_max_relative_error(serial_model, parallel_model)
        gradient_errors = [
            max_relative_error(left.grad, right.grad)
            for left, right in zip(serial_model.parameters(), parallel_model.parameters())
            if left.grad is not None and right.grad is not None
        ]
        gradient_error = max(gradient_errors or [0.0])
        loss_error = max(
            abs(serial_report.tasks[name].loss - parallel_report.tasks[name].loss)
            / max(abs(serial_report.tasks[name].loss), 1.0e-12)
            for name in names
        )
        memory = serial_report.memory
        parallel_trainer.close()

        lines.append(f"tasks: {', '.join(names)} with sample-level missing labels")
        lines.append(f"serial/parallel parameter max relative error: {parameter_error:.3e}")
        lines.append(f"serial/parallel backbone+head gradient max relative error: {gradient_error:.3e}")
        lines.append(f"per-task loss relative error: {loss_error:.3e}")
        lines.append(
            f"cross-task coordination memory ratio: "
            f"elements={memory.element_ratio:.6f}, bytes={memory.byte_ratio:.6f} "
            f"(limit 0.20, pass={memory.passes})"
        )
        for name in names:
            task_report = serial_report.tasks[name]
            lines.append(
                f"  {name}: loss={task_report.loss:.12f}, "
                f"valid={task_report.valid_count}/{task_report.total_count}, "
                f"active={task_report.active}"
            )

        passed = (
            parameter_error < 1.0e-8
            and gradient_error < 1.0e-8
            and loss_error < 1.0e-10
            and memory is not None
            and memory.passes
            and all(report.active for report in serial_report.tasks.values())
        )
        if not passed:
            lines.append("acceptance thresholds were not met")
        return {"passed": passed, "lines": lines}
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        return {
            "passed": False,
            "lines": [f"acceptance error: {type(exc).__name__}: {exc}"],
        }
