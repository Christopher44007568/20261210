"""Deterministic early-stopping policy evaluated at shard boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping

from .errors import InvalidParameterError
from .interval import ConfidenceInterval, wilson_interval


@dataclass(frozen=True)
class EarlyStopConfig:
    """Configuration for stopping after a complete canonical shard.

    The policy never inspects statistics to discard individual permutations.
    It only decides whether the prefix ``0..completed-1`` has enough Monte
    Carlo precision.  Because shards are contiguous canonical index ranges and
    the decision is made after merging a complete shard, worker count and
    execution order cannot change the stopping point.
    """

    enabled: bool = False
    mode: str = "precision"
    min_permutations: int = 200
    target_half_width: float = 0.01
    alpha: float = 0.05
    confidence: float = 0.95

    def __post_init__(self) -> None:
        if self.mode not in {"precision", "significance"}:
            raise InvalidParameterError("early_stop.mode must be 'precision' or 'significance'")
        if self.min_permutations < 1:
            raise InvalidParameterError("early_stop.min_permutations must be positive")
        if not 0.0 < self.target_half_width < 0.5:
            raise InvalidParameterError("early_stop.target_half_width must be in (0, 0.5)")
        if not 0.0 < self.alpha < 1.0:
            raise InvalidParameterError("early_stop.alpha must be in (0, 1)")
        if not 0.0 < self.confidence < 1.0:
            raise InvalidParameterError("early_stop.confidence must be in (0, 1)")

    @classmethod
    def parse(cls, value: object) -> EarlyStopConfig:
        if value is None or value is False:
            return cls(enabled=False)
        if value is True:
            return cls(enabled=True)
        if isinstance(value, EarlyStopConfig):
            return value
        if isinstance(value, Mapping):
            return cls(enabled=True, **dict(value))
        raise InvalidParameterError("early_stop must be None, True, a mapping, or EarlyStopConfig")

    def evaluate(self, extreme_count: int, completed: int) -> tuple[bool, str | None, ConfidenceInterval | None]:
        if not self.enabled or completed < self.min_permutations:
            return False, None, None
        interval = wilson_interval(extreme_count, completed, self.confidence)
        if self.mode == "precision" and interval.half_width <= self.target_half_width:
            return True, "precision_half_width_reached", interval
        if self.mode == "significance":
            if interval.upper < self.alpha:
                return True, "ci_entirely_below_alpha", interval
            if interval.lower > self.alpha:
                return True, "ci_entirely_above_alpha", interval
        return False, None, interval
