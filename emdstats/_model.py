"""Public data model and high-level API for emdstats.

The central object is :class:`Distribution`, a deterministic, mergeable summary
of one empirical distribution: a sorted de-duplicated support with strictly
positive masses stored in compact ``array('d')`` buffers.  It is an *exact*
summary -- every distinct coordinate and its aggregated mass are retained, so
tail quantiles and endpoint mass are never lost.

:class:`EMDStats` tracks the pair of distributions used by the earth-mover
calculator and supports continuous updates and shard merging.
"""

from __future__ import annotations

import json
import math
import sys
from array import array
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from . import _engine, _native

__all__ = [
    "EMDResult",
    "Distribution",
    "DistSummary",
    "Summary",
    "EMDStats",
    "EMDTracker",
    "EMDCounter",
    "ShardConfig",
    "ShardSpec",
    "shard_range",
    "partition_shards",
    "split_shards",
    "iter_shards",
    "merge_all",
    "merge_distributions",
    "emd",
    "sharded_emd",
    "exact_emd",
    "earth_mover_distance",
    "wasserstein_distance",
]

DistributionLike = Union["Distribution", Sequence[Any]]


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------

class EMDResult(float):
    """Distance value (a ``float`` subclass) with calculation diagnostics.

    Instances compare numerically exactly like the underlying float, so they
    drop into ``abs(result - reference)`` assertions and JSON serialization.
    """

    def __new__(
        cls,
        value: float,
        *,
        status: str = _engine.EMDStatus.OK,
        defined: bool = True,
        normalize: bool = True,
        engine: str = "python",
        total_mass_a: float = 0.0,
        total_mass_b: float = 0.0,
        support_a: int = 0,
        support_b: int = 0,
        observation_count_a: int = 0,
        observation_count_b: int = 0,
    ) -> "EMDResult":
        obj = float.__new__(cls, value)
        obj.status = status
        obj.defined = defined
        obj.normalize = normalize
        obj.engine = engine
        obj.total_mass_a = total_mass_a
        obj.total_mass_b = total_mass_b
        obj.support_a = support_a
        obj.support_b = support_b
        obj.observation_count_a = observation_count_a
        obj.observation_count_b = observation_count_b
        return obj

    def to_dict(self) -> Dict[str, Any]:
        return {
            "distance": float(self),
            "status": self.status,
            "defined": self.defined,
            "normalize": self.normalize,
            "engine": self.engine,
            "total_mass_a": self.total_mass_a,
            "total_mass_b": self.total_mass_b,
            "support_a": self.support_a,
            "support_b": self.support_b,
            "observation_count_a": self.observation_count_a,
            "observation_count_b": self.observation_count_b,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"EMDResult({float(self)!r}, status={self.status!r}, engine={self.engine!r})"


# ---------------------------------------------------------------------------
# Backend dispatch
# ---------------------------------------------------------------------------

def _use_native(engine: str) -> bool:
    if engine == "python":
        return False
    if engine == "native":
        return _native.load_native() is not None
    return _native.native_available()


def _merge_arrays(
    xa: array,
    wa: array,
    xb: array,
    wb: array,
    engine: str = "auto",
) -> Tuple[array, array, str]:
    if _use_native(engine):
        try:
            ox, ow = _native.native_merge_arrays(xa, wa, xb, wb)
            return ox, ow, "native-c"
        except Exception:  # pragma: no cover - defensive fallback
            if engine == "native":
                raise
    ox, ow = _engine.merge_sorted(xa, wa, xb, wb)
    return array("d", ox), array("d", ow), "python"


def _w1_value(
    xa: array,
    wa: array,
    xb: array,
    wb: array,
    normalize: bool,
    engine: str = "auto",
) -> Tuple[float, str]:
    if _use_native(engine):
        try:
            return _native.native_w1_array(xa, wa, xb, wb, normalize), "native-c"
        except Exception:  # pragma: no cover - defensive fallback
            if engine == "native":
                raise
    value, _status = _engine.w1_sweep(xa, wa, xb, wb, normalize)
    return value, "python"


def _status_for(len_a: int, len_b: int) -> str:
    if len_a == 0 and len_b == 0:
        return _engine.EMDStatus.BOTH_EMPTY
    if len_a == 0 or len_b == 0:
        return _engine.EMDStatus.ONE_EMPTY
    return _engine.EMDStatus.OK


# ---------------------------------------------------------------------------
# Distribution summary
# ---------------------------------------------------------------------------

class Distribution:
    """Exact sorted weighted support of one empirical distribution.

    Invariants maintained by every constructor and merge:

    * ``xs`` is strictly increasing and contains only finite real floats;
    * ``ws`` has the same length and every mass is strictly positive;
    * duplicate coordinates are aggregated (``1`` and ``1.0`` are the same
      point);
    * zero-weight observations are discarded and counted in
      :attr:`dropped_zero_mass`, never stored as ordinary samples.

    The object is effectively immutable: :meth:`update` and :meth:`merge_into`
    replace the underlying buffers with new ones, while :meth:`merge` returns
    a fresh :class:`Distribution`.
    """

    _FORMAT = "emdstats.distribution/1"

    def __init__(
        self,
        values: Optional[Sequence[Any]] = None,
        weights: Optional[Sequence[Any]] = None,
        *,
        shard_id: Optional[int] = None,
        num_shards: Optional[int] = None,
        name: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        _xs: Optional[array] = None,
        _ws: Optional[array] = None,
        observation_count: Optional[int] = None,
        dropped_zero_mass: int = 0,
    ) -> None:
        if _xs is not None and _ws is not None:
            self._xs = array("d", _xs)
            self._ws = array("d", _ws)
            self._observation_count = (
                observation_count if observation_count is not None else len(self._xs)
            )
            self._dropped_zero_mass = dropped_zero_mass
        else:
            xs, ws, info = _engine.aggregate(
                () if values is None else values, weights
            )
            self._xs = array("d", xs)
            self._ws = array("d", ws)
            self._observation_count = info["ingested"]
            self._dropped_zero_mass = info["dropped_zero_mass"]

        self.shard_id = shard_id
        self.num_shards = num_shards
        self.name = name
        self.metadata: Dict[str, Any] = dict(metadata or {})

    # -- constructors -------------------------------------------------------

    @classmethod
    def empty(cls, *, shard_id: Optional[int] = None, num_shards: Optional[int] = None,
              name: Optional[str] = None) -> "Distribution":
        return cls(
            _xs=array("d"), _ws=array("d"), observation_count=0,
            shard_id=shard_id, num_shards=num_shards, name=name,
        )

    @classmethod
    def from_samples(cls, values: Sequence[Any], **kwargs: Any) -> "Distribution":
        """Build from plain observations; each sample has unit mass."""
        return cls(values=values, weights=None, **kwargs)

    @classmethod
    def from_points(cls, points: Iterable[Tuple[Any, Any]], **kwargs: Any) -> "Distribution":
        """Build from ``(value, mass)`` pairs (duplicates and zero masses handled)."""
        point_list = list(points)
        values = [point[0] for point in point_list]
        weights = [point[1] for point in point_list]
        return cls(values=values, weights=weights, **kwargs)

    @classmethod
    def from_shard(
        cls,
        values: Sequence[Any],
        shard_id: int,
        num_shards: int,
        weights: Optional[Sequence[Any]] = None,
        **kwargs: Any,
    ) -> "Distribution":
        """Build one shard of a deterministic contiguous partition.

        ``shard_id`` is zero-based and ``0 <= shard_id < num_shards``.  The
        shard covers the contiguous slice ``shard_range(len(values), ...)``;
        the tags are stored on the summary and do not affect the math.
        """
        start, end = shard_range(len(values), shard_id, num_shards)
        shard_values = values[start:end]
        shard_weights = None if weights is None else weights[start:end]
        return cls(
            shard_values,
            shard_weights,
            shard_id=shard_id,
            num_shards=num_shards,
            **kwargs,
        )

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Distribution":
        if data.get("format") != cls._FORMAT:
            raise ValueError(
                f"unexpected summary format {data.get('format')!r}; expected {cls._FORMAT!r}"
            )
        xs = array("d", [float(v) for v in data["xs"]])
        ws = array("d", [float(w) for w in data["ws"]])
        if len(xs) != len(ws):
            raise ValueError("summary xs/ws length mismatch")
        return cls(
            _xs=xs,
            _ws=ws,
            observation_count=int(data.get("observation_count", len(xs))),
            dropped_zero_mass=int(data.get("dropped_zero_mass", 0)),
            shard_id=data.get("shard_id"),
            num_shards=data.get("num_shards"),
            name=data.get("name"),
            metadata=data.get("metadata") or {},
        )

    @classmethod
    def from_json(cls, text: str) -> "Distribution":
        return cls.from_dict(json.loads(text))

    # -- basic properties ---------------------------------------------------

    @property
    def xs(self) -> array:
        """Sorted unique coordinates (``array('d')``, strictly increasing)."""
        return self._xs

    @property
    def ws(self) -> array:
        """Positive masses aligned with :attr:`xs`."""
        return self._ws

    def __len__(self) -> int:
        """Number of distinct support points (the summary size metric)."""
        return len(self._xs)

    @property
    def support_count(self) -> int:
        return len(self._xs)

    @property
    def observation_count(self) -> int:
        """Number of raw observations ingested (including zero-weight rows)."""
        return self._observation_count

    @property
    def dropped_zero_mass(self) -> int:
        """Count of zero-weight observations excluded from the support."""
        return self._dropped_zero_mass

    @property
    def total_mass(self) -> float:
        """Sum of retained masses (correctly rounded via ``math.fsum``)."""
        return math.fsum(self._ws)

    @property
    def min_value(self) -> Optional[float]:
        return self._xs[0] if self._xs else None

    @property
    def max_value(self) -> Optional[float]:
        return self._xs[-1] if self._xs else None

    @property
    def endpoint_mass(self) -> Tuple[Optional[float], Optional[float]]:
        """Mass at the minimum and maximum support points.

        Endpoint mass is the first thing a lossy sketch can destroy; the
        exact summary preserves it verbatim through every merge.
        """
        if not self._xs:
            return None, None
        return float(self._ws[0]), float(self._ws[-1])

    def mass_at(self, value: Any) -> float:
        """Return the aggregated mass at ``value`` (0.0 if absent)."""
        target = _engine.as_finite_float(value, "value")
        # Binary search is enough; support is sorted.
        import bisect

        index = bisect.bisect_left(self._xs, target)
        if index < len(self._xs) and self._xs[index] == target:
            return float(self._ws[index])
        return 0.0

    def quantile(self, q: float) -> float:
        """Right-continuous inverse-CDF quantile; ``q=0``/``q=1`` are endpoints."""
        return _engine.weighted_quantile(self._xs, self._ws, q)

    def memory_slots(self) -> int:
        """Summary point slots used for the 1.3x support budget."""
        return len(self._xs)

    def memory_bytes(self) -> int:
        """Approximate retained bytes of the compact numeric buffers."""
        return sys.getsizeof(self._xs) + sys.getsizeof(self._ws) + sys.getsizeof(self)

    def snapshot(self) -> "Distribution":
        """Return an independent copy."""
        return Distribution(
            _xs=array("d", self._xs),
            _ws=array("d", self._ws),
            observation_count=self._observation_count,
            dropped_zero_mass=self._dropped_zero_mass,
            shard_id=self.shard_id,
            num_shards=self.num_shards,
            name=self.name,
            metadata=dict(self.metadata),
        )

    # -- updates and merges -------------------------------------------------

    def update(
        self,
        values: Optional[Sequence[Any]] = None,
        weights: Optional[Sequence[Any]] = None,
        *,
        other: Optional["Distribution"] = None,
    ) -> "Distribution":
        """Absorb a new batch (continuous update) or another summary in place.

        Returns ``self`` for chaining.  Batch aggregation and the sorted merge
        are both deterministic, so feeding the same observations in any chunk
        order yields the same summary up to floating-point rounding.
        """
        if other is not None:
            batch_x, batch_w = other._xs, other._ws
            extra_obs = other._observation_count
            extra_zero = other._dropped_zero_mass
        else:
            xs, ws, info = _engine.aggregate(
                () if values is None else values, weights
            )
            batch_x = array("d", xs)
            batch_w = array("d", ws)
            extra_obs = info["ingested"]
            extra_zero = info["dropped_zero_mass"]

        if len(batch_x) == 0:
            self._observation_count += extra_obs
            self._dropped_zero_mass += extra_zero
            return self
        if len(self._xs) == 0:
            self._xs = array("d", batch_x)
            self._ws = array("d", batch_w)
        else:
            self._xs, self._ws, _backend = _merge_arrays(
                self._xs, self._ws, batch_x, batch_w
            )
        self._observation_count += extra_obs
        self._dropped_zero_mass += extra_zero
        return self

    def add(self, values: Sequence[Any], weights: Optional[Sequence[Any]] = None) -> "Distribution":
        """Alias for :meth:`update` with a raw sample batch."""
        return self.update(values, weights)

    def merge(self, other: "Distribution", *, engine: str = "auto") -> "Distribution":
        """Return the deterministic union of this summary and ``other``."""
        if not isinstance(other, Distribution):
            raise TypeError(f"can only merge Distribution, got {type(other).__name__}")
        if len(self._xs) == 0:
            merged_x = array("d", other._xs)
            merged_w = array("d", other._ws)
            backend = "copy"
        elif len(other._xs) == 0:
            merged_x = array("d", self._xs)
            merged_w = array("d", self._ws)
            backend = "copy"
        else:
            merged_x, merged_w, backend = _merge_arrays(
                self._xs, self._ws, other._xs, other._ws, engine=engine
            )
        return Distribution(
            _xs=merged_x,
            _ws=merged_w,
            observation_count=self._observation_count + other._observation_count,
            dropped_zero_mass=self._dropped_zero_mass + other._dropped_zero_mass,
            metadata={
                "merge_backend": backend,
                "merged_support": len(merged_x),
            },
        )

    def merge_into(self, other: "Distribution") -> "Distribution":
        """In-place merge of ``other`` into this summary (returns ``self``)."""
        merged = self.merge(other)
        self._xs = merged._xs
        self._ws = merged._ws
        self._observation_count = merged._observation_count
        self._dropped_zero_mass = merged._dropped_zero_mass
        self.metadata.update(merged.metadata)
        return self

    def __add__(self, other: "Distribution") -> "Distribution":
        return self.merge(other)

    def __iadd__(self, other: "Distribution") -> "Distribution":
        return self.merge_into(other)

    # -- distance -----------------------------------------------------------

    def emd(
        self,
        other: "Distribution",
        *,
        normalize: bool = True,
        engine: str = "auto",
    ) -> EMDResult:
        """Earth Mover's Distance (1-D Wasserstein-1) to ``other``."""
        if not isinstance(other, Distribution):
            raise TypeError(f"emd expects a Distribution, got {type(other).__name__}")
        value, backend = _w1_value(
            self._xs, self._ws, other._xs, other._ws, normalize, engine
        )
        status = _status_for(len(self._xs), len(other._xs))
        return EMDResult(
            value,
            status=status,
            defined=status == _engine.EMDStatus.OK,
            normalize=normalize,
            engine=backend,
            total_mass_a=self.total_mass,
            total_mass_b=other.total_mass,
            support_a=len(self._xs),
            support_b=len(other._xs),
            observation_count_a=self._observation_count,
            observation_count_b=other._observation_count,
        )

    def wasserstein_1(self, other: "Distribution", **kwargs: Any) -> EMDResult:
        return self.emd(other, **kwargs)

    def distance_to(self, other: "Distribution", **kwargs: Any) -> EMDResult:
        return self.emd(other, **kwargs)

    # -- serialization ------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": self._FORMAT,
            "xs": [float(x) for x in self._xs],
            "ws": [float(w) for w in self._ws],
            "observation_count": self._observation_count,
            "dropped_zero_mass": self._dropped_zero_mass,
            "shard_id": self.shard_id,
            "num_shards": self.num_shards,
            "name": self.name,
            "metadata": self.metadata,
        }

    def to_json(self, *, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Distribution):
            return NotImplemented
        return list(self._xs) == list(other._xs) and list(self._ws) == list(other._ws)

    def __repr__(self) -> str:
        return (
            f"Distribution(support={len(self._xs)}, "
            f"mass={self.total_mass!r}, obs={self._observation_count})"
        )


# Convenience aliases used across the ecosystem.
DistSummary = Distribution
Summary = Distribution


# ---------------------------------------------------------------------------
# Sharding helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ShardConfig:
    """Parameters describing a contiguous shard partition."""

    shard_id: int
    num_shards: int
    shard_size: Optional[int] = None

    def __post_init__(self) -> None:
        if self.num_shards < 1:
            raise ValueError("num_shards must be >= 1")
        if not 0 <= self.shard_id < self.num_shards:
            raise ValueError(
                f"shard_id must satisfy 0 <= shard_id < num_shards "
                f"(got {self.shard_id}/{self.num_shards})"
            )


ShardSpec = ShardConfig


def shard_range(n: int, shard_id: int, num_shards: int) -> Tuple[int, int]:
    """Half-open contiguous slice ``[start, end)`` for one of ``num_shards``.

    The partition is balanced (earlier shards get the remainder) and fully
    deterministic; empty trailing shards are allowed when ``num_shards > n``.
    """
    if num_shards < 1:
        raise ValueError("num_shards must be >= 1")
    if not 0 <= shard_id < num_shards:
        raise ValueError(f"shard_id out of range: {shard_id}/{num_shards}")
    base, remainder = divmod(n, num_shards)
    start = shard_id * base + min(shard_id, remainder)
    end = start + base + (1 if shard_id < remainder else 0)
    return start, end


def partition_shards(
    values: Sequence[Any],
    num_shards: Optional[int] = None,
    *,
    shard_size: Optional[int] = None,
) -> List[Sequence[Any]]:
    """Split ``values`` into deterministic contiguous shards.

    Provide either ``num_shards`` (balanced count partition) or ``shard_size``
    (fixed-size chunks); if neither is given, a single shard is returned.
    """
    n = len(values)
    if shard_size is not None:
        if shard_size < 1:
            raise ValueError("shard_size must be >= 1")
        return [values[start:start + shard_size] for start in range(0, n, shard_size)]
    count = 1 if num_shards is None else num_shards
    return [values[shard_range(n, sid, count)[0]:shard_range(n, sid, count)[1]]
            for sid in range(count)]


split_shards = partition_shards


def iter_shards(values: Sequence[Any], shard_size: int) -> Iterable[Sequence[Any]]:
    """Yield fixed-size contiguous chunks (streaming-friendly)."""
    if shard_size < 1:
        raise ValueError("shard_size must be >= 1")
    for start in range(0, len(values), shard_size):
        yield values[start:start + shard_size]


# ---------------------------------------------------------------------------
# Deterministic many-way merge
# ---------------------------------------------------------------------------

def merge_all(distributions: Iterable[Distribution]) -> Distribution:
    """Merge any number of summaries with order-independent canonical masses.

    Coordinates are sorted once and every coordinate's masses are summed with
    :func:`math.fsum` (correctly rounded), so permuting the input shard order
    yields bit-identical coordinate and mass arrays.  Empty summaries are
    neutral.
    """
    dists = [d for d in distributions if isinstance(d, Distribution) and len(d) > 0]
    if not dists:
        return Distribution.empty()

    buckets: Dict[float, List[float]] = {}
    observation_count = 0
    dropped_zero = 0
    for dist in dists:
        observation_count += dist.observation_count
        dropped_zero += dist.dropped_zero_mass
        for x, w in zip(dist.xs, dist.ws):
            key = float(x)
            bucket = buckets.get(key)
            if bucket is None:
                buckets[key] = [float(w)]
            else:
                bucket.append(float(w))

    xs = sorted(buckets)
    ws = [math.fsum(buckets[x]) for x in xs]
    return Distribution(
        _xs=array("d", xs),
        _ws=array("d", ws),
        observation_count=observation_count,
        dropped_zero_mass=dropped_zero,
        metadata={"merge_backend": "canonical-fsum", "input_shards": len(dists)},
    )


merge_distributions = merge_all


# ---------------------------------------------------------------------------
# Pair tracker (the "two empirical distributions" statistician)
# ---------------------------------------------------------------------------

_SIDE_ALIASES = {
    "a": "a", "A": "a", "0": "a", 0: "a", "left": "a", "x": "a",
    "b": "b", "B": "b", "1": "b", 1: "b", "right": "b", "y": "b",
}


class EMDStats:
    """Stateful tracker for a pair of empirical distributions.

    Use :meth:`add_a` / :meth:`add_b` for continuous ingestion (or
    :meth:`add` with a side selector), :meth:`merge` to combine trackers from
    different shard workers in any order, and :meth:`distance` for the current
    earth mover's distance.
    """

    def __init__(
        self,
        *,
        shard_id: Optional[int] = None,
        num_shards: Optional[int] = None,
        name: Optional[str] = None,
    ) -> None:
        self.a = Distribution.empty()
        self.b = Distribution.empty()
        self.shard_id = shard_id
        self.num_shards = num_shards
        self.name = name

    @staticmethod
    def _side(side: Union[str, int]) -> str:
        try:
            return _SIDE_ALIASES[side]
        except KeyError as exc:
            raise ValueError(f"unknown side {side!r}; use 'a'/'b' (or 0/1)") from exc

    def add(
        self,
        side: Union[str, int],
        values: Sequence[Any],
        weights: Optional[Sequence[Any]] = None,
    ) -> "EMDStats":
        target = self.a if self._side(side) == "a" else self.b
        target.update(values, weights)
        return self

    def add_a(self, values: Sequence[Any], weights: Optional[Sequence[Any]] = None) -> "EMDStats":
        self.a.update(values, weights)
        return self

    def add_b(self, values: Sequence[Any], weights: Optional[Sequence[Any]] = None) -> "EMDStats":
        self.b.update(values, weights)
        return self

    # Verbose aliases for streaming callers.
    update_a = add_a
    update_b = add_b
    push_a = add_a
    push_b = add_b
    observe_a = add_a
    observe_b = add_b

    def merge(self, other: "EMDStats", *, engine: str = "auto") -> "EMDStats":
        """Return a new tracker combining both sides with ``other``."""
        if not isinstance(other, EMDStats):
            raise TypeError(f"can only merge EMDStats, got {type(other).__name__}")
        combined = EMDStats()
        combined.a = self.a.merge(other.a, engine=engine)
        combined.b = self.b.merge(other.b, engine=engine)
        return combined

    def merge_into(self, other: "EMDStats") -> "EMDStats":
        self.a.merge_into(other.a)
        self.b.merge_into(other.b)
        return self

    @classmethod
    def merge_all(cls, trackers: Iterable["EMDStats"]) -> "EMDStats":
        """Merge many shard trackers canonically (order-independent)."""
        tracker_list = list(trackers)
        combined = cls()
        combined.a = merge_all(t.a for t in tracker_list)
        combined.b = merge_all(t.b for t in tracker_list)
        return combined

    def distance(self, *, normalize: bool = True, engine: str = "auto") -> EMDResult:
        return self.a.emd(self.b, normalize=normalize, engine=engine)

    def emd(self, *, normalize: bool = True, engine: str = "auto") -> EMDResult:
        return self.distance(normalize=normalize, engine=engine)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": "emdstats.tracker/1",
            "a": self.a.to_dict(),
            "b": self.b.to_dict(),
            "shard_id": self.shard_id,
            "num_shards": self.num_shards,
            "name": self.name,
        }

    def to_json(self, *, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EMDStats":
        tracker = cls(
            shard_id=data.get("shard_id"),
            num_shards=data.get("num_shards"),
            name=data.get("name"),
        )
        tracker.a = Distribution.from_dict(data["a"])
        tracker.b = Distribution.from_dict(data["b"])
        return tracker

    def __repr__(self) -> str:
        return f"EMDStats(a={self.a!r}, b={self.b!r})"


EMDTracker = EMDStats
EMDCounter = EMDStats


# ---------------------------------------------------------------------------
# Functional API
# ---------------------------------------------------------------------------

def _coerce_distribution(
    obj: DistributionLike,
    weights: Optional[Sequence[Any]] = None,
) -> Distribution:
    if isinstance(obj, Distribution):
        if weights is not None:
            raise ValueError("weights cannot be supplied when the input is already a Distribution")
        return obj
    if isinstance(obj, (str, bytes)):
        raise TypeError(
            "a path/string is not a sample sequence; use emdstats.io.load_series or the CLI"
        )
    sequence = list(obj)
    if sequence and all(
        isinstance(point, (tuple, list)) and len(point) == 2
        and not isinstance(point, (str, bytes))
        for point in sequence
    ):
        return Distribution.from_points(sequence)  # type: ignore[arg-type]
    return Distribution(sequence, weights)


def emd(
    a: DistributionLike,
    b: Optional[DistributionLike] = None,
    *,
    weights_a: Optional[Sequence[Any]] = None,
    weights_b: Optional[Sequence[Any]] = None,
    normalize: bool = True,
    engine: str = "auto",
) -> EMDResult:
    """Compute the earth mover's distance between two empirical distributions.

    Accepts either two :class:`Distribution` summaries or two raw sample
    sequences (optionally with weights).  Weighted ``(value, mass)`` pairs
    are also accepted as a single sequence.  Returns an :class:`EMDResult`
    (a float subclass) with status and mass diagnostics.

    The default ``normalize=True`` computes the probability W1 matching the
    standard empirical-distribution definition.  Pass ``normalize=False`` for
    the raw mass-scale transport cost.
    """
    if b is None:
        raise TypeError("emd() requires two distributions or sample sequences")
    dist_a = _coerce_distribution(a, weights_a)
    dist_b = _coerce_distribution(b, weights_b)
    return dist_a.emd(dist_b, normalize=normalize, engine=engine)


def exact_emd(
    a: DistributionLike,
    b: DistributionLike,
    *,
    weights_a: Optional[Sequence[Any]] = None,
    weights_b: Optional[Sequence[Any]] = None,
    normalize: bool = True,
) -> EMDResult:
    """Exact stdlib reference kernel (pure-Python sweep, no C acceleration)."""
    return emd(
        a, b,
        weights_a=weights_a,
        weights_b=weights_b,
        normalize=normalize,
        engine="python",
    )


def sharded_emd(
    a: Sequence[Any],
    b: Sequence[Any],
    *,
    num_shards: Optional[int] = None,
    shard_size: Optional[int] = None,
    weights_a: Optional[Sequence[Any]] = None,
    weights_b: Optional[Sequence[Any]] = None,
    normalize: bool = True,
    engine: str = "auto",
) -> EMDResult:
    """Compute EMD by partitioning each side into shards and merging summaries.

    ``num_shards`` and ``shard_size`` are the sharding parameters (exactly one
    may be given; neither means a single shard).  Each shard becomes an exact
    :class:`Distribution` tagged with its ``shard_id``/``num_shards``; the
    canonical :func:`merge_all` reduction is order-independent, so feeding
    shards in any order or splitting differently yields the same distance as
    the bulk calculation.  Weight sequences are partitioned with the same
    deterministic cuts.
    """
    def build_shards(values: Sequence[Any], weights: Optional[Sequence[Any]]) -> List[Distribution]:
        chunks = partition_shards(values, num_shards=num_shards, shard_size=shard_size)
        count = len(chunks)
        distributions: List[Distribution] = []
        for shard_id, chunk in enumerate(chunks):
            if weights is None:
                shard_weights = None
            else:
                # Reproduce the same contiguous cut on the weights sequence.
                if shard_size is not None:
                    start = shard_id * shard_size
                    end = min(len(weights), start + shard_size)
                else:
                    start, end = shard_range(len(values), shard_id, count)
                shard_weights = list(weights)[start:end]
            distributions.append(
                Distribution(chunk, shard_weights, shard_id=shard_id, num_shards=count)
            )
        return distributions

    merged_a = merge_all(build_shards(a, weights_a))
    merged_b = merge_all(build_shards(b, weights_b))
    return merged_a.emd(merged_b, normalize=normalize, engine=engine)


def earth_mover_distance(
    a: DistributionLike,
    b: DistributionLike,
    weights_a: Optional[Sequence[Any]] = None,
    weights_b: Optional[Sequence[Any]] = None,
    normalize: bool = True,
) -> EMDResult:
    """Semantic alias for :func:`emd`."""
    return emd(
        a, b,
        weights_a=weights_a,
        weights_b=weights_b,
        normalize=normalize,
    )


def wasserstein_distance(
    u_values: DistributionLike,
    v_values: DistributionLike,
    u_weights: Optional[Sequence[Any]] = None,
    v_weights: Optional[Sequence[Any]] = None,
) -> EMDResult:
    """scipy-compatible signature for normalized 1-D Wasserstein-1."""
    return emd(
        u_values,
        v_values,
        weights_a=u_weights,
        weights_b=v_weights,
        normalize=True,
    )
