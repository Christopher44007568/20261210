"""Bin schemes: fixed business edges, equal-width and dynamic quantile bins.

Convention (the contract shared with the independent reference in
:mod:`psi.reference`)
----------------------
A scheme with ``K`` bins stores exactly ``K - 1`` *internal* cut points
``c[0] < (or <=) c[1] ...``.  Bins are open-ended at both extremes so that
every finite/non-finite-but-numeric sample (including ``+/-inf`` and huge
values) is assigned to exactly one bin -- tail samples are never dropped:

    bin 0      : ``x < c[0]``
    bin i      : ``c[i-1] <= x < c[i]``   (1 <= i <= K-2)
    bin K - 1  : ``x >= c[K-2]``

Equivalently ``bin_index(x) = bisect_right(cuts, x)``: a value sitting on a
cut belongs to the upper/right bin, matching numpy/pandas half-open
``[edge_i, edge_{i+1})`` semantics for internal edges.

Cuts may contain equal adjacent values only for *dynamic* schemes built on
ties (e.g. a constant feature).  Then the interval between two equal cuts is
empty and the corresponding bin stays in the report as an explicit
``structural_empty`` bin -- it is never merged away.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Sequence

STRATEGY_FIXED = "fixed"
STRATEGY_WIDTH = "width"
STRATEGY_QUANTILE = "quantile"


class BinSchemeError(ValueError):
    """Raised when a bin scheme cannot be constructed or merged."""


def _finite_float(value: Any) -> float:
    """Coerce a numeric value to float, mapping overflowing ints to inf."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, float):
        return value
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            return math.inf if value > 0 else -math.inf
    return float(value)


def _finite_or_none(value: Any) -> float | None:
    """Coerce for edge fitting; return None for missing/unparseable/non-finite."""
    try:
        converted = _finite_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return converted if math.isfinite(converted) else None


def _interpolate(x0: float, x1: float, t: float) -> float:
    """Linear interpolation with an overflow-safe fallback.

    The standard type-7 expression ``x0 + (x1 - x0) * t`` matches numpy for
    ordinary data, but ``x1 - x0`` overflows to inf when the endpoints are
    opposite extremes near ``sys.float_info.max``.  The weighted-average form
    ``x0*(1-t) + x1*t`` stays finite for ``t in [0, 1]``.
    """
    result = x0 + (x1 - x0) * t
    if math.isfinite(result):
        return result
    return x0 * (1.0 - t) + x1 * t


def quantile_cuts(reference: Sequence[Any], n_bins: int, *, method: str = "linear") -> tuple[float, ...]:
    """Deterministic equal-frequency internal cuts (type-7 linear quantile).

    Uses the same definition as ``numpy.quantile(..., method="linear")`` /
    R type 7: for ``p = j / K``, ``h = (n - 1) * p`` and linear
    interpolation between the two neighbouring order statistics.  Only the
    ``K - 1`` interior quantiles are returned; the min/max quantiles become
    the open outer tails.
    """
    if method != "linear":
        raise BinSchemeError(f"unsupported quantile method: {method!r} (only 'linear' is implemented)")
    k = int(n_bins)
    if k < 2:
        raise BinSchemeError("n_bins must be >= 2")
    values = [v for v in (_finite_or_none(item) for item in reference) if v is not None]
    n = len(values)
    if n == 0:
        raise BinSchemeError("cannot build dynamic quantile bins from an empty reference")
    values.sort()
    cuts: list[float] = []
    last = n - 1
    for j in range(1, k):
        h = last * (j / k)
        lo = math.floor(h)
        if lo >= last:
            q = values[-1]
        else:
            frac = h - lo
            q = _interpolate(values[lo], values[lo + 1], frac)
        cuts.append(q)
    return tuple(cuts)


def equal_width_cuts(reference: Sequence[Any], n_bins: int) -> tuple[float, ...]:
    """Deterministic equal-width internal cuts over ``[min, max]``.

    For a constant reference every cut equals the constant; the general
    assignment rule then keeps all K slots with explicit hollow bins.
    """
    k = int(n_bins)
    if k < 2:
        raise BinSchemeError("n_bins must be >= 2")
    values = [v for v in (_finite_or_none(item) for item in reference) if v is not None]
    if not values:
        raise BinSchemeError("cannot build equal-width bins from an empty reference")
    low = min(values)
    high = max(values)
    if high == low:
        return (low,) * (k - 1)
    # Weighted interpolation per cut avoids overflow in (high - low) for
    # extreme spans such as -1e308..1e308.
    return tuple(_interpolate(low, high, j / k) for j in range(1, k))


@dataclass(frozen=True)
class BinScheme:
    """Immutable K-bin partition defined by ``n_bins - 1`` internal cuts."""

    cuts: tuple[float, ...]
    n_bins: int
    strategy: str = STRATEGY_FIXED
    name: str = ""

    def __post_init__(self) -> None:
        k = int(self.n_bins)
        cuts = tuple(float(c) for c in self.cuts)
        if k < 2:
            raise BinSchemeError("n_bins must be >= 2")
        if len(cuts) != k - 1:
            raise BinSchemeError(
                f"expected {k - 1} internal cuts for {k} bins, got {len(cuts)}"
            )
        for index, cut in enumerate(cuts):
            if not math.isfinite(cut):
                raise BinSchemeError(f"cut at index {index} must be finite, got {cut!r}")
        for index in range(1, len(cuts)):
            if cuts[index - 1] > cuts[index]:
                raise BinSchemeError(
                    f"cuts must be non-decreasing: {cuts[index - 1]!r} > {cuts[index]!r} at {index}"
                )
        object.__setattr__(self, "n_bins", k)
        object.__setattr__(self, "cuts", cuts)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    @classmethod
    def fixed(
        cls,
        cuts: Sequence[Any],
        n_bins: int | None = None,
        *,
        name: str = "",
        strict: bool = True,
    ) -> "BinScheme":
        """Build a scheme from internal cut points.

        If ``n_bins`` is omitted it is inferred as ``len(cuts) + 1``.
        With ``strict=True`` (default) adjacent cuts must be strictly
        increasing; duplicate cuts are allowed for dynamic/tie schemes via
        :meth:`quantile` or by passing ``strict=False``.
        """
        cut_tuple = tuple(_finite_float(c) for c in cuts)
        k = int(n_bins) if n_bins is not None else len(cut_tuple) + 1
        if strict and any(cut_tuple[i - 1] == cut_tuple[i] for i in range(1, len(cut_tuple))):
            raise BinSchemeError(
                "fixed cuts must be strictly increasing; use BinScheme(..., strict=False) "
                "or build a quantile scheme to keep explicit structural-empty bins"
            )
        return cls(cut_tuple, k, strategy=STRATEGY_FIXED, name=name)

    @classmethod
    def from_edges(
        cls,
        edges: Sequence[Any],
        n_bins: int,
        *,
        name: str = "",
    ) -> "BinScheme":
        """Build from K+1 full edges such as ``[e0, e1, ..., eK]``.

        The outer edges are recorded only as semantics; assignment always
        uses the K-1 interior edges and routes out-of-range samples into the
        open tail bins (no sample is ignored).
        """
        edge_tuple = tuple(_finite_float(e) for e in edges)
        k = int(n_bins)
        if len(edge_tuple) != k + 1:
            raise BinSchemeError(f"full edges for {k} bins must have {k + 1} entries, got {len(edge_tuple)}")
        if any(edge_tuple[i - 1] > edge_tuple[i] for i in range(1, len(edge_tuple))):
            raise BinSchemeError("edges must be non-decreasing")
        return cls(edge_tuple[1:-1], k, strategy=STRATEGY_FIXED, name=name)

    @classmethod
    def quantile(cls, reference: Sequence[Any], n_bins: int = 10, *, name: str = "") -> "BinScheme":
        """Dynamic equal-frequency binning fitted on the reference batch."""
        cuts = quantile_cuts(reference, n_bins)
        return cls(cuts, int(n_bins), strategy=STRATEGY_QUANTILE, name=name)

    @classmethod
    def equal_width(cls, reference: Sequence[Any], n_bins: int = 10, *, name: str = "") -> "BinScheme":
        """Dynamic equal-width binning fitted on the reference batch."""
        cuts = equal_width_cuts(reference, n_bins)
        return cls(cuts, int(n_bins), strategy=STRATEGY_WIDTH, name=name)

    # ------------------------------------------------------------------
    # Assignment
    # ------------------------------------------------------------------
    def assign(self, value: Any) -> int:
        """Return the bin index for one numeric value (0..n_bins-1)."""
        if isinstance(value, float) and math.isnan(value):
            raise BinSchemeError("NaN cannot be assigned to an ordered bin; track it as invalid")
        return bisect_right(self.cuts, value)

    def assign_many(self, values: Sequence[Any]) -> list[int]:
        return [self.assign(v) for v in values]

    # ------------------------------------------------------------------
    # Introspection / boundary validation
    # ------------------------------------------------------------------
    @property
    def strict_edges(self) -> bool:
        return all(self.cuts[i - 1] < self.cuts[i] for i in range(1, len(self.cuts)))

    @property
    def is_constant_reference(self) -> bool:
        """True when every cut is the same value (constant reference data)."""
        return len(self.cuts) > 0 and all(c == self.cuts[0] for c in self.cuts)

    def interval_bounds(self, index: int) -> tuple[float | None, float | None]:
        if index < 0 or index >= self.n_bins:
            raise IndexError(index)
        lower = self.cuts[index - 1] if index >= 1 else None
        upper = self.cuts[index] if index < len(self.cuts) else None
        return lower, upper

    def interval_label(self, index: int) -> str:
        lower, upper = self.interval_bounds(index)
        low_text = "-inf" if lower is None else _format_edge(lower)
        high_text = "+inf" if upper is None else _format_edge(upper)
        if lower is None:
            return f"(-inf, {high_text})"
        if upper is None:
            return f"[{low_text}, +inf)"
        if lower == upper:
            return f"[{low_text}, {high_text})"  # structurally empty cell
        return f"[{low_text}, {high_text})"

    def is_structural_empty(self, index: int) -> bool:
        """A bin whose interval is empty because adjacent cuts coincide."""
        lower, upper = self.interval_bounds(index)
        return lower is not None and upper is not None and lower == upper

    def audit_boundaries(self) -> dict[str, Any]:
        """One extra deterministic boundary-validation pass.

        For every cut it checks the ownership rule with an independent
        linear predicate and probes the largest float just below the cut.
        Returns a report dict; raises :class:`BinSchemeError` on any
        inconsistency (which would indicate a broken convention).
        """
        checks: list[dict[str, Any]] = []
        for cut_index, cut in enumerate(self.cuts):
            linear_index = sum(1 for c in self.cuts if c <= cut)
            bisect_index = bisect_right(self.cuts, cut)
            if linear_index != bisect_index:
                raise BinSchemeError(
                    f"boundary audit failed at cut {cut_index}={cut!r}: "
                    f"linear={linear_index} bisect={bisect_index}"
                )
            below = math.nextafter(cut, -math.inf)
            below_index = sum(1 for c in self.cuts if c <= below)
            if below_index > cut_index:
                raise BinSchemeError(f"boundary audit: neighbor below cut {cut!r} moved past cut")
            checks.append(
                {
                    "cut_index": cut_index,
                    "cut": cut,
                    "owner_bin": bisect_index,
                    "below_neighbor_bin": below_index,
                }
            )
        return {
            "n_bins": self.n_bins,
            "strict_edges": self.strict_edges,
            "constant_reference": self.is_constant_reference,
            "boundary_checks": checks,
        }

    def same_partition(self, other: "BinScheme") -> bool:
        return self.n_bins == other.n_bins and self.cuts == other.cuts

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_bins": self.n_bins,
            "cuts": list(self.cuts),
            "strategy": self.strategy,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BinScheme":
        return cls(
            cuts=tuple(data["cuts"]),
            n_bins=int(data["n_bins"]),
            strategy=str(data.get("strategy", STRATEGY_FIXED)),
            name=str(data.get("name", "")),
        )


def _format_edge(value: float) -> str:
    if math.isinf(value):
        return "+inf" if value > 0 else "-inf"
    if value == int(value) and abs(value) < 1e16:
        return repr(int(value))
    return repr(value)
