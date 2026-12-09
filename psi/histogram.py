"""Fixed-length bin histogram: the only long-lived bin state.

The state is exactly ``K`` integer counts plus a reference to the immutable
:class:`~psi.bins.BinScheme`.  It never stores samples or per-batch records,
so memory is O(K) and does not grow with the number of batches or samples.
Merging two histograms is element-wise integer addition, which is exact and
order-independent.
"""

from __future__ import annotations
import sys
from bisect import bisect_right
from typing import Any, Iterable, Sequence

from .bins import BinScheme, BinSchemeError


class BinHistogram:
    __slots__ = ("scheme", "counts", "invalid")

    def __init__(self, scheme: BinScheme, counts: Sequence[int] | None = None, invalid: int = 0):
        self.scheme = scheme
        if counts is None:
            self.counts = [0] * scheme.n_bins
        else:
            counts = [int(c) for c in counts]
            if len(counts) != scheme.n_bins:
                raise BinSchemeError(
                    f"count vector length {len(counts)} != n_bins {scheme.n_bins}"
                )
            if any(c < 0 for c in counts):
                raise BinSchemeError("bin counts must be non-negative")
            self.counts = counts
        self.invalid = int(invalid)

    # ------------------------------------------------------------------
    # Updates (hot path)
    # ------------------------------------------------------------------
    def add(self, value: Any) -> None:
        """Assign one numeric value and increment its bin."""
        if value is None:
            self.invalid += 1
            return
        if isinstance(value, float) and value != value:  # NaN
            self.invalid += 1
            return
        self.counts[bisect_right(self.scheme.cuts, value)] += 1

    def add_many(self, values: Iterable[Any]) -> int:
        """Assign a batch of values in one tight loop; return assigned count."""
        counts = self.counts
        cuts = self.scheme.cuts
        br = bisect_right
        invalid = 0
        assigned = 0
        for value in values:
            if value is None:
                invalid += 1
                continue
            if isinstance(value, float) and value != value:  # NaN
                invalid += 1
                continue
            counts[br(cuts, value)] += 1
            assigned += 1
        self.invalid += invalid
        return assigned

    def add_histogram(self, other: "BinHistogram") -> None:
        """Add another histogram's counts into this one (in place)."""
        self.merge(other)

    # ------------------------------------------------------------------
    # Merging / algebra
    # ------------------------------------------------------------------
    def merge(self, other: "BinHistogram") -> "BinHistogram":
        if not self.scheme.same_partition(other.scheme):
            raise BinSchemeError(
                "cannot merge histograms with different bin partitions "
                f"({self.scheme.to_dict()} vs {other.scheme.to_dict()})"
            )
        for i, other_count in enumerate(other.counts):
            self.counts[i] += other_count
        self.invalid += other.invalid
        return self

    def merged(self, other: "BinHistogram") -> "BinHistogram":
        result = self.copy()
        result.merge(other)
        return result

    def copy(self) -> "BinHistogram":
        return BinHistogram(self.scheme, list(self.counts), self.invalid)

    # ------------------------------------------------------------------
    # Views / serialization
    # ------------------------------------------------------------------
    @property
    def total(self) -> int:
        """Number of values assigned to ordered bins (the PSI denominator)."""
        return sum(self.counts)

    @property
    def seen(self) -> int:
        """All accepted values including explicit invalid (NaN/None) ones."""
        return self.total + self.invalid

    def proportions(self) -> list[float]:
        total = self.total
        if total == 0:
            return [0.0] * self.scheme.n_bins
        return [count / total for count in self.counts]

    def state_size_bytes(self) -> int:
        """Deterministic in-memory footprint of the fixed bin state.

        Covers the count list, every count integer and the cut tuple/floats.
        It is a function of K only -- feeding more batches never changes it.
        """
        count_bytes = sys.getsizeof(self.counts) + sum(sys.getsizeof(c) for c in self.counts)
        cut_bytes = sys.getsizeof(self.scheme.cuts) + sum(sys.getsizeof(c) for c in self.scheme.cuts)
        return count_bytes + cut_bytes + sys.getsizeof(self.invalid)

    def state_summary(self) -> dict[str, Any]:
        return {
            "n_bins": self.scheme.n_bins,
            "counts": list(self.counts),
            "invalid": self.invalid,
            "total": self.total,
            "state_size_bytes": self.state_size_bytes(),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "scheme": self.scheme.to_dict(),
            "counts": list(self.counts),
            "invalid": self.invalid,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BinHistogram":
        return cls(BinScheme.from_dict(data["scheme"]), data["counts"], int(data.get("invalid", 0)))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"BinHistogram(k={self.scheme.n_bins}, counts={self.counts}, invalid={self.invalid})"
