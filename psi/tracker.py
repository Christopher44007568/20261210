"""Streaming PSI trackers and the multi-feature :class:`PSI` facade.

State model
-----------
Each feature owns one immutable :class:`BinScheme` and two fixed-length
:class:`BinHistogram` counters (baseline/reference and current/monitor).
Every ``update`` only touches O(1) count slots, and merging batches is an
element-wise integer addition.  No sample rows or batch histories are
retained, so state size stays O(K) per feature regardless of how many batches
or samples are processed.
"""

from __future__ import annotations
from typing import Any, Mapping, Sequence

from .bins import (
    STRATEGY_FIXED,
    STRATEGY_QUANTILE,
    STRATEGY_WIDTH,
    BinScheme,
)
from .core import build_feature_report
from .histogram import BinHistogram
from .inputs import as_columns
from .model import (
    AGG_MAX,
    ZERO_EPSILON,
    PSIReport,
    FeaturePSI,
)

DEFAULT_N_BINS = 10
DEFAULT_STABLE_MAX = 0.10
DEFAULT_WATCH_MAX = 0.25


class PSITracker:
    """Single-feature streaming PSI accumulator."""

    def __init__(
        self,
        scheme: BinScheme,
        *,
        name: str = "",
        zero_policy: str = ZERO_EPSILON,
        zero_epsilon: float = 1e-12,
        smooth_alpha: float = 1.0,
        stable_max: float = DEFAULT_STABLE_MAX,
        watch_max: float = DEFAULT_WATCH_MAX,
        baseline_counts: Sequence[int] | None = None,
        current_counts: Sequence[int] | None = None,
        baseline_invalid: int = 0,
        current_invalid: int = 0,
    ):
        self.scheme = scheme
        self.name = name or scheme.name or "feature"
        self.zero_policy = zero_policy
        self.zero_epsilon = zero_epsilon
        self.smooth_alpha = smooth_alpha
        self.stable_max = stable_max
        self.watch_max = watch_max
        self.baseline = BinHistogram(scheme, baseline_counts, baseline_invalid)
        self.current = BinHistogram(scheme, current_counts, current_invalid)

    # ------------------------------------------------------------------
    # Construction / fitting
    # ------------------------------------------------------------------
    @classmethod
    def fit(
        cls,
        reference: Sequence[Any],
        n_bins: int = DEFAULT_N_BINS,
        strategy: str = STRATEGY_QUANTILE,
        *,
        name: str = "",
        zero_policy: str = ZERO_EPSILON,
        zero_epsilon: float = 1e-12,
        smooth_alpha: float = 1.0,
        stable_max: float = DEFAULT_STABLE_MAX,
        watch_max: float = DEFAULT_WATCH_MAX,
    ) -> "PSITracker":
        """Fit a dynamic scheme on the complete reference and count it."""
        scheme = make_scheme(reference, n_bins, strategy, name=name)
        tracker = cls(
            scheme,
            name=name or scheme.name,
            zero_policy=zero_policy,
            zero_epsilon=zero_epsilon,
            smooth_alpha=smooth_alpha,
            stable_max=stable_max,
            watch_max=watch_max,
        )
        tracker.add_baseline(reference)
        return tracker

    @classmethod
    def fixed(
        cls,
        cuts: Sequence[Any],
        n_bins: int | None = None,
        *,
        name: str = "",
        reference: Sequence[Any] | None = None,
        **kwargs: Any,
    ) -> "PSITracker":
        scheme = BinScheme.fixed(cuts, n_bins, name=name)
        tracker = cls(scheme, name=name or scheme.name, **kwargs)
        if reference is not None:
            tracker.add_baseline(reference)
        return tracker

    # ------------------------------------------------------------------
    # Updates
    # ------------------------------------------------------------------
    def add_baseline(self, values: Sequence[Any]) -> int:
        return self.baseline.add_many(values)

    def update_many(self, values: Sequence[Any]) -> int:
        """Feed one current/monitor batch (hot path)."""
        return self.current.add_many(values)

    def update(self, value: Any) -> None:
        """Feed a single current value."""
        self.current.add(value)

    def add_current(self, values: Sequence[Any]) -> int:
        return self.update_many(values)

    # ------------------------------------------------------------------
    # Merging
    # ------------------------------------------------------------------
    def merge(self, other: "PSITracker") -> "PSITracker":
        """Merge another tracker's baseline and current counts in place."""
        if not self.scheme.same_partition(other.scheme):
            raise ValueError(
                f"cannot merge tracker {self.name!r} with {other.name!r}: bin partitions differ"
            )
        self.baseline.merge(other.baseline)
        self.current.merge(other.current)
        return self

    def merge_current(self, other: "PSITracker") -> "PSITracker":
        self.current.merge(other.current)
        return self

    def merged(self, other: "PSITracker") -> "PSITracker":
        result = self.copy()
        result.merge(other)
        return result

    def copy(self) -> "PSITracker":
        return PSITracker(
            self.scheme,
            name=self.name,
            zero_policy=self.zero_policy,
            zero_epsilon=self.zero_epsilon,
            smooth_alpha=self.smooth_alpha,
            stable_max=self.stable_max,
            watch_max=self.watch_max,
            baseline_counts=list(self.baseline.counts),
            current_counts=list(self.current.counts),
            baseline_invalid=self.baseline.invalid,
            current_invalid=self.current.invalid,
        )

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    def report(self) -> FeaturePSI:
        return build_feature_report(
            self.name,
            self.scheme,
            self.baseline.counts,
            self.current.counts,
            base_invalid=self.baseline.invalid,
            current_invalid=self.current.invalid,
            zero_policy=self.zero_policy,
            zero_epsilon=self.zero_epsilon,
            smooth_alpha=self.smooth_alpha,
            stable_max=self.stable_max,
            watch_max=self.watch_max,
        )

    def psi(self) -> float:
        return self.report().psi

    def state_size_bytes(self) -> int:
        return self.baseline.state_size_bytes() + self.current.state_size_bytes()

    def state_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "scheme": self.scheme.to_dict(),
            "zero_policy": self.zero_policy,
            "zero_epsilon": self.zero_epsilon,
            "smooth_alpha": self.smooth_alpha,
            "stable_max": self.stable_max,
            "watch_max": self.watch_max,
            "baseline": self.baseline.to_dict()["counts"],
            "current": self.current.to_dict()["counts"],
            "baseline_invalid": self.baseline.invalid,
            "current_invalid": self.current.invalid,
        }

    @classmethod
    def from_state_dict(cls, state: Mapping[str, Any]) -> "PSITracker":
        scheme = BinScheme.from_dict(state["scheme"])
        return cls(
            scheme,
            name=str(state.get("name", "")),
            zero_policy=str(state.get("zero_policy", ZERO_EPSILON)),
            zero_epsilon=float(state.get("zero_epsilon", 1e-12)),
            smooth_alpha=float(state.get("smooth_alpha", 1.0)),
            stable_max=float(state.get("stable_max", DEFAULT_STABLE_MAX)),
            watch_max=float(state.get("watch_max", DEFAULT_WATCH_MAX)),
            baseline_counts=state.get("baseline"),
            current_counts=state.get("current"),
            baseline_invalid=int(state.get("baseline_invalid", 0)),
            current_invalid=int(state.get("current_invalid", 0)),
        )


def make_scheme(
    reference: Sequence[Any],
    n_bins: int = DEFAULT_N_BINS,
    strategy: str = STRATEGY_QUANTILE,
    *,
    name: str = "",
    cuts: Sequence[Any] | None = None,
) -> BinScheme:
    """Build a scheme from a reference column using the requested strategy."""
    if cuts is not None:
        return BinScheme.fixed(cuts, n_bins, name=name)
    if strategy == STRATEGY_QUANTILE:
        return BinScheme.quantile(reference, n_bins, name=name)
    if strategy == STRATEGY_WIDTH:
        return BinScheme.equal_width(reference, n_bins, name=name)
    if strategy == STRATEGY_FIXED:
        raise ValueError("strategy='fixed' requires explicit cuts")
    raise ValueError(f"unknown bin strategy: {strategy!r}")


class PSI:
    """Multi-feature streaming Population Stability Index monitor.

    Typical flow::

        monitor = PSI(n_bins=10, strategy="quantile")
        monitor.fit_baseline({"age": base_age, "income": base_income})
        for batch in current_batches:
            monitor.update_current(batch)
        report = monitor.report()

    Fixed business edges are supplied via ``schemes={"age": BinScheme.fixed(...)}``.
    """

    def __init__(
        self,
        *,
        n_bins: int = DEFAULT_N_BINS,
        strategy: str = STRATEGY_QUANTILE,
        schemes: Mapping[str, BinScheme] | None = None,
        feature_names: Sequence[str] | None = None,
        zero_policy: str = ZERO_EPSILON,
        zero_epsilon: float = 1e-12,
        smooth_alpha: float = 1.0,
        stable_max: float = DEFAULT_STABLE_MAX,
        watch_max: float = DEFAULT_WATCH_MAX,
        aggregation: str = AGG_MAX,
    ):
        self.n_bins = int(n_bins)
        self.strategy = strategy
        self.feature_names = list(feature_names) if feature_names else None
        self.zero_policy = zero_policy
        self.zero_epsilon = zero_epsilon
        self.smooth_alpha = smooth_alpha
        self.stable_max = stable_max
        self.watch_max = watch_max
        self.aggregation = aggregation
        self.trackers: dict[str, PSITracker] = {}
        for name, scheme in (schemes or {}).items():
            self.trackers[str(name)] = self._new_tracker(str(name), scheme)

    def _new_tracker(self, name: str, scheme: BinScheme) -> PSITracker:
        return PSITracker(
            scheme,
            name=name,
            zero_policy=self.zero_policy,
            zero_epsilon=self.zero_epsilon,
            smooth_alpha=self.smooth_alpha,
            stable_max=self.stable_max,
            watch_max=self.watch_max,
        )

    def scheme(self, feature: str) -> BinScheme:
        return self.trackers[feature].scheme

    def has_feature(self, feature: str) -> bool:
        return feature in self.trackers

    def fit_schemes(self, data: Any) -> "PSI":
        """Fit dynamic bin schemes on complete reference columns (no counts).

        Features that already have a scheme (e.g. supplied via ``schemes=``)
        are left untouched.  Use :meth:`add_baseline` afterwards to feed the
        reference in batches while keeping the fixed edges.
        """
        columns = as_columns(data, self.feature_names)
        for name, column in columns.items():
            if name not in self.trackers:
                scheme = make_scheme(column, self.n_bins, self.strategy, name=name)
                self.trackers[name] = self._new_tracker(name, scheme)
        return self

    def _ingest(self, data: Any, side: str) -> "PSI":
        columns = as_columns(data, self.feature_names)
        for name, column in columns.items():
            tracker = self.trackers.get(name)
            if tracker is None:
                raise KeyError(
                    f"feature {name!r} has no fitted scheme; call fit_baseline()/"
                    "fit_schemes() first or pass schemes= to PSI(...)"
                )
            if side == "baseline":
                tracker.add_baseline(column)
            else:
                tracker.update_many(column)
        return self

    def fit_baseline(self, data: Any) -> "PSI":
        """Fit dynamic schemes on the complete baseline and count it once."""
        self.fit_schemes(data)
        return self.add_baseline(data)

    def add_baseline(self, data: Any) -> "PSI":
        """Add more baseline batches to already-fitted features."""
        return self._ingest(data, "baseline")

    def update_current(self, data: Any) -> "PSI":
        """Add one current/monitor batch (dict columns, row mappings or rows)."""
        return self._ingest(data, "current")

    def update_batch(self, data: Any) -> "PSI":
        return self.update_current(data)

    def add_batch(self, data: Any) -> "PSI":
        return self.update_current(data)

    def add_batches(
        self,
        current_batches: Sequence[Any] | None = None,
        baseline_batches: Sequence[Any] | None = None,
    ) -> "PSI":
        for batch in baseline_batches or ():
            self.add_baseline(batch)
        for batch in current_batches or ():
            self.update_current(batch)
        return self

    def merge(self, other: "PSI") -> "PSI":
        """Merge another monitor's per-feature counts (order-independent)."""
        for name, other_tracker in other.trackers.items():
            tracker = self.trackers.get(name)
            if tracker is None:
                self.trackers[name] = other_tracker.copy()
            else:
                tracker.merge(other_tracker)
        return self

    def report(self, aggregation: str | None = None) -> PSIReport:
        features = [self.trackers[name].report() for name in self._ordered_names()]
        return PSIReport(
            features=features,
            aggregation=aggregation or self.aggregation,
            stable_max=self.stable_max,
            watch_max=self.watch_max,
        )

    def _ordered_names(self) -> list[str]:
        if self.feature_names:
            return [str(n) for n in self.feature_names if str(n) in self.trackers] + [
                n for n in self.trackers if n not in {str(x) for x in self.feature_names}
            ]
        return list(self.trackers.keys())

    def psi(self, feature: str | None = None) -> float | dict[str, float]:
        if feature is not None:
            return self.trackers[feature].psi()
        return {name: tracker.psi() for name, tracker in self.trackers.items()}

    def state_size_bytes(self) -> int:
        return sum(tracker.state_size_bytes() for tracker in self.trackers.values())

    def state_dict(self) -> dict[str, Any]:
        return {
            "n_bins": self.n_bins,
            "strategy": self.strategy,
            "aggregation": self.aggregation,
            "stable_max": self.stable_max,
            "watch_max": self.watch_max,
            "zero_policy": self.zero_policy,
            "zero_epsilon": self.zero_epsilon,
            "smooth_alpha": self.smooth_alpha,
            "features": {name: tracker.state_dict() for name, tracker in self.trackers.items()},
        }

    @classmethod
    def from_state_dict(cls, state: Mapping[str, Any]) -> "PSI":
        monitor = cls(
            n_bins=int(state.get("n_bins", DEFAULT_N_BINS)),
            strategy=str(state.get("strategy", STRATEGY_QUANTILE)),
            aggregation=str(state.get("aggregation", AGG_MAX)),
            stable_max=float(state.get("stable_max", DEFAULT_STABLE_MAX)),
            watch_max=float(state.get("watch_max", DEFAULT_WATCH_MAX)),
            zero_policy=str(state.get("zero_policy", ZERO_EPSILON)),
            zero_epsilon=float(state.get("zero_epsilon", 1e-12)),
            smooth_alpha=float(state.get("smooth_alpha", 1.0)),
        )
        for name, tracker_state in state.get("features", {}).items():
            monitor.trackers[name] = PSITracker.from_state_dict(tracker_state)
        return monitor

    @classmethod
    def from_batches(
        cls,
        baseline_batches: Sequence[Any],
        current_batches: Sequence[Any],
        **kwargs: Any,
    ) -> "PSI":
        """Build a monitor from batches without concatenating the streams.

        The baseline batches are concatenated once for deterministic edge
        fitting and baseline counting; current batches are streamed through
        fixed-length counters and merged in arrival order (order-independent).
        To fit edges from a separate complete reference and count the baseline
        in batches, use ``PSI(...).fit_schemes(reference).add_baseline(batch)``.
        """
        monitor = cls(**kwargs)
        base_columns = _concat_batches(baseline_batches)
        monitor.fit_baseline(base_columns)
        monitor.add_batches(current_batches=list(current_batches))
        return monitor


def _concat_batches(batches: Sequence[Any]) -> dict[str, list[Any]]:
    merged: dict[str, list[Any]] = {}
    for batch in batches:
        columns = as_columns(batch)
        for name, values in columns.items():
            merged.setdefault(name, []).extend(values)
    return merged


# ---------------------------------------------------------------------------
# One-shot functional API
# ---------------------------------------------------------------------------
def psi_score(
    baseline: Sequence[Any],
    current: Sequence[Any],
    n_bins: int = DEFAULT_N_BINS,
    strategy: str = STRATEGY_QUANTILE,
    *,
    cuts: Sequence[Any] | None = None,
    zero_policy: str = ZERO_EPSILON,
    zero_epsilon: float = 1e-12,
    smooth_alpha: float = 1.0,
    stable_max: float = DEFAULT_STABLE_MAX,
    watch_max: float = DEFAULT_WATCH_MAX,
) -> float:
    """Compute the PSI scalar for one feature from complete columns."""
    if cuts is not None:
        tracker = PSITracker.fixed(
            cuts,
            n_bins,
            reference=baseline,
            zero_policy=zero_policy,
            zero_epsilon=zero_epsilon,
            smooth_alpha=smooth_alpha,
            stable_max=stable_max,
            watch_max=watch_max,
        )
    else:
        tracker = PSITracker.fit(
            baseline,
            n_bins,
            strategy,
            zero_policy=zero_policy,
            zero_epsilon=zero_epsilon,
            smooth_alpha=smooth_alpha,
            stable_max=stable_max,
            watch_max=watch_max,
        )
    tracker.update_many(current)
    return tracker.psi()


def psi_detail(
    baseline: Sequence[Any],
    current: Sequence[Any],
    n_bins: int = DEFAULT_N_BINS,
    strategy: str = STRATEGY_QUANTILE,
    *,
    name: str = "feature_0",
    cuts: Sequence[Any] | None = None,
    **kwargs: Any,
) -> FeaturePSI:
    """Return the full :class:`FeaturePSI` breakdown for one feature."""
    if cuts is not None:
        tracker = PSITracker.fixed(cuts, n_bins, name=name, **kwargs)
    else:
        tracker = PSITracker.fit(baseline, n_bins, strategy, name=name, **kwargs)
    if cuts is not None:
        tracker.add_baseline(baseline)
    tracker.update_many(current)
    return tracker.report()


def evaluate(
    baseline: Any,
    current: Any,
    *,
    n_bins: int = DEFAULT_N_BINS,
    strategy: str = STRATEGY_QUANTILE,
    schemes: Mapping[str, BinScheme] | None = None,
    **kwargs: Any,
) -> PSIReport:
    """One-shot multi-feature PSI report from two complete datasets."""
    monitor = PSI(
        n_bins=n_bins,
        strategy=strategy,
        schemes=schemes,
        **{k: v for k, v in kwargs.items() if k in (
            "feature_names", "zero_policy", "zero_epsilon", "smooth_alpha",
            "stable_max", "watch_max", "aggregation",
        )},
    )
    monitor.fit_baseline(baseline)
    monitor.update_current(current)
    return monitor.report()
