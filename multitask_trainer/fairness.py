from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence
from typing import Mapping

from .config import FairnessMode


@dataclass
class TaskFairnessState:
    loss_ema: float = 0.0
    gradient_norm_ema: float = 0.0
    observations: int = 0

    def observe(self, loss: float, gradient_norm: float, ema_alpha: float) -> None:
        loss = float(loss)
        gradient_norm = float(gradient_norm)
        if self.observations == 0:
            self.loss_ema = loss
            self.gradient_norm_ema = gradient_norm
        else:
            self.loss_ema = (1.0 - ema_alpha) * self.loss_ema + ema_alpha * loss
            self.gradient_norm_ema = (
                (1.0 - ema_alpha) * self.gradient_norm_ema + ema_alpha * gradient_norm
            )
        self.observations += 1


class FairnessTracker:
    def __init__(self, task_names: Sequence[str], config) -> None:
        self.config = config
        self.states = {name: TaskFairnessState() for name in task_names}

    def coefficients(self, task_weights: Mapping[str, float]) -> dict[str, float]:
        if self.config.fairness == FairnessMode.EQUAL:
            return {name: float(weight) for name, weight in task_weights.items()}

        raw: dict[str, float] = {}
        for name, base_weight in task_weights.items():
            state = self.states[name]
            if state.observations == 0 or state.loss_ema <= 1.0e-12:
                raw[name] = float(base_weight)
            else:
                raw[name] = float(base_weight) / (state.loss_ema + 1.0e-12)

        mean_base = sum(task_weights.values()) / len(task_weights)
        mean_raw = sum(raw.values()) / len(raw)
        normalization = mean_base / max(mean_raw, 1.0e-12)

        coefficients: dict[str, float] = {}
        for name, base_weight in task_weights.items():
            factor = raw[name] * normalization / max(float(base_weight), 1.0e-12)
            factor = min(
                self.config.fairness_max_factor,
                max(self.config.fairness_min_factor, factor),
            )
            coefficients[name] = float(base_weight) * factor
        return coefficients

    def observe(self, task_reports: Mapping[str, object]) -> None:
        for name, report in task_reports.items():
            state = self.states[name]
            state.observe(
                loss=getattr(report, "loss", 0.0),
                gradient_norm=getattr(report, "gradient_norm", 0.0),
                ema_alpha=self.config.fairness_ema,
            )

    def loss_shares(self) -> dict[str, float]:
        total = sum(state.loss_ema for state in self.states.values())
        if total <= 0.0:
            return {name: 1.0 / len(self.states) for name in self.states}
        return {name: state.loss_ema / total for name, state in self.states.items()}
