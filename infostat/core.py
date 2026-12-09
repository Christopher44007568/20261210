"""Streaming information-statistics collector and shard merging.

Design invariants
-----------------

* The only stored state is the sparse joint count map
  ``{(x, y): count}`` plus small missing-item counters.  There is no
  preallocated vocabulary: memory grows only with the number of categories
  (and pairs) actually observed.
* Marginal counts are *derived* from the joint map at report time, so merging
  shards is plain exact integer addition of joint maps.  Addition is
  commutative and associative: merge order cannot change the result.
* :meth:`InformationStats.snapshot` copies the counts into an immutable
  :class:`~infostat.snapshot.Snapshot`; later updates never alter a published
  snapshot, even when they introduce brand-new categories.
"""

from __future__ import annotations

import math
import operator
import sys
from collections.abc import Iterable, Mapping
from typing import Any

from .mathcore import base_divisor
from .snapshot import MissingInfo, Snapshot

__all__ = [
    "MISSING",
    "MissingSentinel",
    "InformationStats",
    "Shard",
    "merge_shards",
    "merge_counts",
    "pair_counts",
]


class MissingSentinel:
    """Singleton marker for a missing category used in ``category`` mode."""

    _instance: "MissingSentinel | None" = None

    def __new__(cls) -> "MissingSentinel":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "MISSING"

    def __str__(self) -> str:
        return "<missing>"

    def __reduce__(self):
        return (MissingSentinel, ())


MISSING = MissingSentinel()

POLICY_EXCLUDE = "exclude"
POLICY_CATEGORY = "category"
_VALID_POLICIES = (POLICY_EXCLUDE, POLICY_CATEGORY)


class InformationStats:
    """Accumulate joint ``(x, y)`` observations and publish reports.

    Parameters
    ----------
    base:
        Log base for reported quantities: ``"nat"`` (default), ``"bit"`` /
        ``"log2"``, ``"log10"``, or any positive numeric base.
    missing_policy:
        ``"exclude"`` (default) drops records with a missing label from the
        joint distribution while counting them in the missing counters;
        ``"category"`` folds missing labels into a dedicated ``MISSING``
        category that participates in entropy/MI.
    missing_values:
        Additional label values treated as missing (e.g. ``("", "NA")``).
        ``None`` and float ``NaN`` are always treated as missing.
    name:
        Optional human-readable shard/stream name carried for diagnostics.
    """

    __slots__ = (
        "name",
        "_base",
        "_base_name",
        "_divisor",
        "_policy",
        "_extra_missing",
        "_joint",
        "_total",
        "_missing",
    )

    def __init__(
        self,
        *,
        base: str | float = "nat",
        missing_policy: str = POLICY_EXCLUDE,
        missing_values: Iterable[Any] = (),
        name: str | None = None,
    ) -> None:
        policy = str(missing_policy).strip().lower()
        if policy not in _VALID_POLICIES:
            raise ValueError(
                f"missing_policy must be one of {_VALID_POLICIES}, got {missing_policy!r}"
            )
        self.name = name
        self._base = base
        self._base_name = base if isinstance(base, str) else repr(base)
        self._divisor = base_divisor(base)
        self._policy = policy
        extras = frozenset(missing_values)
        # NaN cannot live in a set lookup reliably; guard it separately.
        self._extra_missing = extras if extras else None
        self._joint: dict[tuple[object, object], int] = {}
        self._total = 0
        self._missing = MissingInfo()

    # ------------------------------------------------------------------ props

    @property
    def base(self) -> str:
        return self._base_name

    @property
    def missing_policy(self) -> str:
        return self._policy

    @property
    def total(self) -> int:
        """Exact weight of joint observations currently stored."""
        return self._total

    @property
    def missing(self) -> MissingInfo:
        return self._missing

    @property
    def joint_counts(self) -> Mapping[tuple[object, object], int]:
        """Live sparse joint count map (read-only view)."""
        from types import MappingProxyType

        return MappingProxyType(self._joint)

    def category_count(self) -> int:
        """Number of distinct joint pairs currently stored."""
        return len(self._joint)

    def state_bytes_estimate(self) -> int:
        """Rough in-memory size of the sparse count store in bytes."""
        total_bytes = 0
        for key, count in self._joint.items():
            total_bytes += sys.getsizeof(key)
            total_bytes += sys.getsizeof(count)
            for label in key:
                total_bytes += sys.getsizeof(label)
        total_bytes += sys.getsizeof(self._joint)
        return total_bytes

    # ----------------------------------------------------------------- update

    def _is_missing_label(self, value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, float) and math.isnan(value):
            return True
        extras = self._extra_missing
        if extras is not None and value in extras:
            return True
        return False

    def _account_missing(self, x_missing: bool, y_missing: bool, weight: int) -> None:
        info = self._missing
        self._missing = MissingInfo(
            total=info.total + weight,
            x=info.x + (weight if x_missing else 0),
            y=info.y + (weight if y_missing else 0),
            both=info.both + (weight if (x_missing and y_missing) else 0),
        )

    def update(self, x: Any, y: Any, count: int = 1) -> None:
        """Add one joint observation ``(x, y)`` (or ``count`` copies).

        ``count`` must be a positive integer (used by pre-aggregated shards).
        This is the hot path: one sparse dict increment plus integer totals.
        """
        weight = count if type(count) is int else operator.index(count)
        if weight <= 0:
            raise ValueError("count must be a positive integer")

        extras = self._extra_missing
        x_missing = (
            x is None
            or (isinstance(x, float) and math.isnan(x))
            or (extras is not None and x in extras)
        )
        y_missing = (
            y is None
            or (isinstance(y, float) and math.isnan(y))
            or (extras is not None and y in extras)
        )
        if x_missing or y_missing:
            if self._policy == POLICY_EXCLUDE:
                self._account_missing(x_missing, y_missing, weight)
                return
            if x_missing:
                x = MISSING
            if y_missing:
                y = MISSING
            self._account_missing(x_missing, y_missing, weight)

        key = (x, y)
        joint = self._joint
        joint[key] = joint.get(key, 0) + weight
        self._total += weight

    # Backward-friendly aliases.
    add = update
    observe = update

    def update_many(self, records: Iterable[tuple[Any, Any] | tuple[Any, Any, int]]) -> int:
        """Ingest an iterable of ``(x, y)`` or ``(x, y, count)`` records."""
        applied = 0
        for record in records:
            if len(record) == 3:  # type: ignore[arg-type]
                x, y, count = record
                self.update(x, y, count)
            else:
                x, y = record
                self.update(x, y)
            applied += 1
        return applied

    def add_pairs(self, pairs: Iterable[tuple[Any, Any]]) -> None:
        """Convenience bulk ingestion of plain ``(x, y)`` pairs."""
        for x, y in pairs:
            self.update(x, y)

    # -------------------------------------------------------------- marginals

    def marginal_counts(self) -> tuple[dict[Any, int], dict[Any, int]]:
        """Derive exact ``(counts_x, counts_y)`` from the joint map."""
        marginal_x: dict[Any, int] = {}
        marginal_y: dict[Any, int] = {}
        for (x, y), count in self._joint.items():
            marginal_x[x] = marginal_x.get(x, 0) + count
            marginal_y[y] = marginal_y.get(y, 0) + count
        return marginal_x, marginal_y

    # -------------------------------------------------------------- snapshots

    def snapshot(self, *, revision: int | None = None) -> Snapshot:
        """Publish an immutable snapshot of the current state."""
        marginal_x, marginal_y = self.marginal_counts()
        if revision is None:
            revision = self._total + self._missing.total
        return Snapshot(
            joint=self._joint,
            marginal_x=marginal_x,
            marginal_y=marginal_y,
            missing=self._missing,
            base_name=self._base_name,
            divisor=self._divisor,
            revision=revision,
        )

    def report(self):
        """Convenience: publish a snapshot and return its metric report."""
        return self.snapshot().report()

    # ----------------------------------------------------------------- merge

    def merge_from(self, other: "InformationStats | Snapshot | Mapping") -> "InformationStats":
        """Add another shard's exact counts into this collector (in place)."""
        self._missing = _accumulate_into(self._joint, self._missing, other, self._policy)
        if isinstance(other, InformationStats):
            self._total += other._total
        elif isinstance(other, Snapshot):
            self._total += other.report().total
        else:
            self._total += sum(int(value) for value in other.values())  # type: ignore[union-attr]
        return self

    def merged(self, *shards: "InformationStats | Snapshot | Mapping") -> "InformationStats":
        """Return a new collector containing this state plus all ``shards``."""
        result = InformationStats(
            base=self._base,
            missing_policy=self._policy,
            name=self.name,
        )
        result._joint.update(self._joint)
        result._total = self._total
        result._missing = self._missing
        for shard in shards:
            result.merge_from(shard)
        return result

    def __add__(self, other: "InformationStats | Snapshot | Mapping") -> "InformationStats":
        return self.merged(other)

    def __iadd__(self, other: "InformationStats | Snapshot | Mapping") -> "InformationStats":
        return self.merge_from(other)

    def __len__(self) -> int:
        return len(self._joint)

    def __repr__(self) -> str:
        return (
            f"InformationStats(name={self.name!r}, pairs={len(self._joint)}, "
            f"total={self._total}, policy={self._policy!r}, base={self._base_name!r})"
        )


# A shard is just an InformationStats in the multi-shard workflow; the alias
# makes merge APIs read naturally.
Shard = InformationStats


def _missing_add(target: MissingInfo, source: MissingInfo) -> MissingInfo:
    return MissingInfo(
        total=target.total + source.total,
        x=target.x + source.x,
        y=target.y + source.y,
        both=target.both + source.both,
    )


def _accumulate_into(
    joint: dict[tuple[object, object], int],
    missing: MissingInfo,
    source: "InformationStats | Snapshot | Mapping",
    policy: str,
) -> MissingInfo:
    if isinstance(source, InformationStats):
        if source._policy != policy:
            raise ValueError(
                "cannot merge collectors with different missing_policy "
                f"({policy!r} vs {source._policy!r}); normalize policy first"
            )
        for key, count in source._joint.items():
            joint[key] = joint.get(key, 0) + count
        return _missing_add(missing, source._missing)

    if isinstance(source, Snapshot):
        for key, count in source.joint.items():
            joint[key] = joint.get(key, 0) + int(count)
        return _missing_add(missing, source.missing)

    if isinstance(source, Mapping):
        for key, count in source.items():
            if not isinstance(key, tuple) or len(key) != 2:
                raise TypeError(
                    "raw count shard must map (x, y) tuple keys to integer counts"
                )
            joint[key] = joint.get(key, 0) + operator.index(count)
        return missing

    raise TypeError(
        "shards must be InformationStats, Snapshot, or a mapping of (x, y) -> count; "
        f"got {type(source).__name__}"
    )


def merge_shards(
    shards: Iterable["InformationStats | Snapshot | Mapping"],
    *,
    base: str | float = "nat",
    missing_policy: str = POLICY_EXCLUDE,
    name: str | None = None,
) -> InformationStats:
    """Merge any number of shards into one collector.

    The result is independent of the order in which shards are supplied
    because merging is exact integer addition of joint count maps.
    """
    merged = InformationStats(base=base, missing_policy=missing_policy, name=name)
    missing = merged._missing
    for shard in shards:
        merged._missing = _accumulate_into(merged._joint, missing, shard, merged._policy)
        missing = merged._missing
        if isinstance(shard, InformationStats):
            merged._total += shard._total
        elif isinstance(shard, Snapshot):
            merged._total += shard.report().total
        else:
            merged._total += sum(operator.index(value) for value in shard.values())
    return merged


def merge_counts(
    *count_maps: Mapping[tuple[object, object], int],
) -> dict[tuple[object, object], int]:
    """Pure functional merge of raw ``{(x, y): count}`` maps (order-free)."""
    result: dict[tuple[object, object], int] = {}
    for count_map in count_maps:
        for key, count in count_map.items():
            result[key] = result.get(key, 0) + operator.index(count)
    return result


def pair_counts(records: Iterable[tuple[Any, Any] | tuple[Any, Any, int]]) -> dict[tuple[Any, Any], int]:
    """Build a sparse joint count map directly from records."""
    result: dict[tuple[Any, Any], int] = {}
    for record in records:
        if len(record) == 3:  # type: ignore[arg-type]
            x, y, count = record
            weight = operator.index(count)
        else:
            x, y = record
            weight = 1
        key = (x, y)
        result[key] = result.get(key, 0) + weight
    return result
