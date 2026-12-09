"""Immutable public result object and JSON serialization."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from .interval import ConfidenceInterval


@dataclass(frozen=True)
class PermutationResult:
    statistic: float
    alternative: str
    tail: str
    p_value: float
    p_value_raw: float
    p_value_corrected: float
    correction: str
    extreme_count: int
    evaluated_permutations: int
    requested_permutations: int
    seed: int
    stream: str
    dataset_fingerprint: str
    p_confidence_interval: ConfidenceInterval | None
    null_quantiles: dict[str, float]
    quantile_method: str
    workers: int
    shard_count: int
    chunk_count: int
    early_stopped: bool
    stop_reason: str | None
    elapsed_seconds: float
    state_budget: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def significant(self, alpha: float = 0.05) -> bool:
        return self.p_value < alpha

    def canonical_core(self) -> dict[str, Any]:
        """Fields that must be identical for worker/shard/repeat invariance."""
        return {
            "statistic": self.statistic,
            "alternative": self.alternative,
            "tail": self.tail,
            "p_value": self.p_value,
            "p_value_raw": self.p_value_raw,
            "p_value_corrected": self.p_value_corrected,
            "correction": self.correction,
            "extreme_count": self.extreme_count,
            "evaluated_permutations": self.evaluated_permutations,
            "seed": self.seed,
            "stream": self.stream,
            "dataset_fingerprint": self.dataset_fingerprint,
            "p_confidence_interval": (
                self.p_confidence_interval.to_dict() if self.p_confidence_interval else None
            ),
            "null_quantiles": dict(sorted(self.null_quantiles.items())),
            "quantile_method": self.quantile_method,
            "early_stopped": self.early_stopped,
            "stop_reason": self.stop_reason,
        }

    def fingerprint(self) -> str:
        payload = json.dumps(self.canonical_core(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        if self.p_confidence_interval is not None:
            data["p_confidence_interval"] = self.p_confidence_interval.to_dict()
        data["fingerprint"] = self.fingerprint()
        return data

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)
