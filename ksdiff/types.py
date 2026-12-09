from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class KSDiffResult:
    """Exact two-sample Kolmogorov-Smirnov result.

    ``statistic`` is ``max_x |F_A(x) - F_B(x)|``.  ``location`` is the smallest
    observed coordinate at which the exact maximum is attained under the
    right-continuous empirical-CDF convention (all equal values are processed
    as one jump).
    """

    statistic: float
    location: Any = None
    n_a: int = 0
    n_b: int = 0
    missing_a: int = 0
    missing_b: int = 0
    raw_count_a: int = 0
    raw_count_b: int = 0
    direction: int = 0
    d_plus: float = 0.0
    d_plus_location: Any = None
    d_minus: float = 0.0
    d_minus_location: Any = None
    best_numerator: int = 0
    denominator: int = 0
    status: str = "ok"
    backend: str = "python"
    counts_a_at_location: int = 0
    counts_b_at_location: int = 0
    p_value: Optional[float] = None
    p_value_method: str = "asymptotic_two_sample_ks"
    significant: Optional[bool] = None
    alpha: float = 0.05
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def __iter__(self):
        return iter((self.statistic, self.location))

    def to_dict(self) -> dict[str, Any]:
        return {
            "statistic": self.statistic,
            "location": self.location,
            "n_a": self.n_a,
            "n_b": self.n_b,
            "missing_a": self.missing_a,
            "missing_b": self.missing_b,
            "raw_count_a": self.raw_count_a,
            "raw_count_b": self.raw_count_b,
            "direction": self.direction,
            "d_plus": self.d_plus,
            "d_plus_location": self.d_plus_location,
            "d_minus": self.d_minus,
            "d_minus_location": self.d_minus_location,
            "best_numerator": self.best_numerator,
            "denominator": self.denominator,
            "status": self.status,
            "backend": self.backend,
            "counts_a_at_location": self.counts_a_at_location,
            "counts_b_at_location": self.counts_b_at_location,
            "p_value": self.p_value,
            "p_value_method": self.p_value_method,
            "significant": self.significant,
            "alpha": self.alpha,
            "diagnostics": dict(self.diagnostics),
        }

    @property
    def ks_statistic(self) -> float:
        return self.statistic

    @property
    def max_location(self) -> Any:
        return self.location

    @property
    def max_difference_location(self) -> Any:
        return self.location
