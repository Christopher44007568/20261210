"""Overflow-safe numerical core for ``infostat``.

The library stores exact integer counts and only turns them into floating
point when a report is produced.  Every information quantity is expressed as
a sum of non-negative cell terms using ``math.fsum`` and a cancellation-safe
log-ratio, so that:

* zero / unseen categories contribute exactly ``0`` (``0 * log 0`` is never
  evaluated);
* rare categories keep their full contribution (no probability is clipped);
* counts far above ``1e308`` do not cause overflow or ``NaN`` in conditional
  terms;
* results stay within a few ulps of a high-precision ``Decimal`` reference.

All formulas are evaluated in natural logs first; base conversion is a single
division by ``ln(base)`` at the end.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping

LN2 = math.log(2.0)
LN10 = math.log(10.0)

_NAMED_BASES: dict[str, float] = {
    "nat": 1.0,
    "nats": 1.0,
    "natural": 1.0,
    "ln": 1.0,
    "e": 1.0,
    "bit": LN2,
    "bits": LN2,
    "shannon": LN2,
    "log2": LN2,
    "2": LN2,
    "hartley": LN10,
    "hartleys": LN10,
    "dit": LN10,
    "dits": LN10,
    "decimal": LN10,
    "log10": LN10,
    "10": LN10,
}


def base_divisor(base: str | float | int) -> float:
    """Return ``ln(base)``; natural log base uses divisor ``1.0``."""
    if isinstance(base, str):
        key = base.strip().lower()
        try:
            return _NAMED_BASES[key]
        except KeyError as exc:
            raise ValueError(
                f"unsupported base {base!r}; use 'nat', 'bit'/'log2', "
                "'log10', or a positive finite numeric base"
            ) from exc
    divisor = math.log(float(base))
    if not math.isfinite(divisor) or divisor <= 0.0:
        raise ValueError("base must be a positive finite number other than 1")
    return divisor


def log_count(count: int) -> float:
    """Natural logarithm of a positive integer count.

    ``math.log`` already scales huge ints internally; the fallback keeps the
    property for platforms/builds where it raises.
    """
    if count <= 0:
        raise ValueError("log_count requires a positive count")
    try:
        return math.log(count)
    except OverflowError:  # pragma: no cover - defensive
        bit = count.bit_length() - 1
        shift = min(bit, 53)
        high = count >> max(bit - 53, 0)
        mantissa = high / float(1 << shift)
        return bit * LN2 + math.log(mantissa)


def log_ratio(numerator: int, denominator: int) -> float:
    """Return ``ln(numerator / denominator)`` accurately for positive ints.

    Near-equal ratios go through ``math.log1p`` so that a log ratio as small
    as ``~1/N`` is not destroyed by subtracting two ~``ln N`` floats.  The
    function is symmetric in spirit and never overflows for arbitrary-size
    integer counts.
    """
    if numerator <= 0 or denominator <= 0:
        raise ValueError("log_ratio requires positive integer arguments")
    if numerator == denominator:
        return 0.0
    if numerator < denominator:
        if numerator * 2 >= denominator:
            return math.log1p(-((denominator - numerator) / denominator))
        return log_count(numerator) - log_count(denominator)
    if denominator * 2 >= numerator:
        return -math.log1p(-((numerator - denominator) / numerator))
    return log_count(numerator) - log_count(denominator)


def entropy_from_counts(
    counts: Mapping[object, int] | Iterable[int],
    total: int | None = None,
    divisor: float = 1.0,
) -> float:
    """Entropy of a sparse positive count mapping, in the requested base.

    ``counts`` maps category labels to exact integer counts (or is an iterable
    of counts).  Zero/negative entries are skipped: their probability is zero
    and their entropy contribution is exactly zero.
    """
    if isinstance(counts, Mapping):
        values = list(counts.values())
        if total is None:
            total = sum(values)
    else:
        values = list(counts)
        if total is None:
            total = sum(values)
    if total <= 0:
        return 0.0

    def terms() -> Iterable[float]:
        for count in values:
            if count is None or count <= 0:
                continue
            probability = count / total
            yield -probability * log_ratio(count, total)

    return math.fsum(terms()) / divisor


@dataclass(frozen=True, slots=True)
class MetricBundle:
    """All scalar information quantities for one joint count state (nats)."""

    total: int
    distinct_x: int
    distinct_y: int
    distinct_pairs: int
    entropy_x: float
    entropy_y: float
    entropy_joint: float
    mutual_information: float
    conditional_x_given_y: float
    conditional_y_given_x: float
    consistency_residual: float


def compute_metrics(
    joint: Mapping[tuple[object, object], int],
    marginal_x: Mapping[object, int],
    marginal_y: Mapping[object, int],
    total: int,
    divisor: float = 1.0,
) -> MetricBundle:
    """Compute the full metric bundle from exact joint/marginal counts.

    Conditional entropies are summed directly over joint cells as
    ``p_xy * ln(n_y / n_xy)``; every summand is non-negative and uses the
    stable :func:`log_ratio`, which is the term the brief calls out as the
    overflow-sensitive one.
    """
    if total <= 0 or not joint:
        return MetricBundle(
            total=0,
            distinct_x=len(marginal_x),
            distinct_y=len(marginal_y),
            distinct_pairs=0,
            entropy_x=0.0,
            entropy_y=0.0,
            entropy_joint=0.0,
            mutual_information=0.0,
            conditional_x_given_y=0.0,
            conditional_y_given_x=0.0,
            consistency_residual=0.0,
        )

    entropy_x_nat = entropy_from_counts(marginal_x, total)
    entropy_y_nat = entropy_from_counts(marginal_y, total)
    entropy_joint_nat = entropy_from_counts(joint, total)

    mi_terms: list[float] = []
    h_x_given_y_terms: list[float] = []
    h_y_given_x_terms: list[float] = []
    for (label_x, label_y), joint_count in joint.items():
        if joint_count <= 0:
            continue
        count_x = marginal_x[label_x]
        count_y = marginal_y[label_y]
        probability = joint_count / total

        # ln(N * n_xy / (n_x * n_y))
        mi_log_ratio = log_ratio(joint_count, count_x) - log_ratio(count_y, total)
        mi_terms.append(probability * mi_log_ratio)

        # H(X|Y) cell contribution: p_xy * ln(n_y / n_xy)
        h_x_given_y_terms.append(
            probability * (-log_ratio(joint_count, count_y))
        )
        # H(Y|X) cell contribution: p_xy * ln(n_x / n_xy)
        h_y_given_x_terms.append(
            probability * (-log_ratio(joint_count, count_x))
        )

    mi_nat = math.fsum(mi_terms)
    h_x_given_y_nat = math.fsum(h_x_given_y_terms)
    h_y_given_x_nat = math.fsum(h_y_given_x_terms)

    # Integer counts make the true quantities non-negative; clamp only
    # rounding-scale signed noise (far below the 1e-10 accuracy contract).
    if mi_nat < 0.0 and mi_nat > -1e-12:
        mi_nat = 0.0
    if h_x_given_y_nat < 0.0 and h_x_given_y_nat > -1e-12:
        h_x_given_y_nat = 0.0
    if h_y_given_x_nat < 0.0 and h_y_given_x_nat > -1e-12:
        h_y_given_x_nat = 0.0

    identity_xy = entropy_x_nat + entropy_y_nat - entropy_joint_nat
    identity_xcond = entropy_x_nat - h_x_given_y_nat
    identity_ycond = entropy_y_nat - h_y_given_x_nat
    residual = max(
        abs(mi_nat - identity_xy),
        abs(mi_nat - identity_xcond),
        abs(mi_nat - identity_ycond),
    )

    return MetricBundle(
        total=total,
        distinct_x=len(marginal_x),
        distinct_y=len(marginal_y),
        distinct_pairs=len(joint),
        entropy_x=entropy_x_nat / divisor,
        entropy_y=entropy_y_nat / divisor,
        entropy_joint=entropy_joint_nat / divisor,
        mutual_information=mi_nat / divisor,
        conditional_x_given_y=h_x_given_y_nat / divisor,
        conditional_y_given_x=h_y_given_x_nat / divisor,
        consistency_residual=residual / divisor,
    )


def conditional_breakdown(
    joint: Mapping[tuple[object, object], int],
    marginal_condition: Mapping[object, int],
    given: str,
    divisor: float = 1.0,
) -> list[dict[str, object]]:
    """Per-condition conditional entropy breakdown.

    For ``given="y"`` this returns ``H(X | Y=y)`` for every observed ``y``
    (and symmetrically ``H(Y | X=x)`` for ``given="x"``).  Each row is a
    finite, non-negative term bounded by ``ln(number_of_ alternatives)``;
    rows carry the condition count and the weighted global contribution.
    """
    if given == "y":
        groups: dict[object, list[tuple[int, int]]] = {}
        for (label_x, label_y), count in joint.items():
            groups.setdefault(label_y, []).append((count, marginal_condition[label_y]))
    elif given == "x":
        groups = {}
        for (label_x, label_y), count in joint.items():
            groups.setdefault(label_x, []).append((count, marginal_condition[label_x]))
    else:
        raise ValueError("given must be 'x' or 'y'")

    total = sum(marginal_condition.values())
    rows: list[dict[str, object]] = []
    for condition_label, cells in groups.items():
        condition_count = marginal_condition[condition_label]
        terms = [
            -(cell_count / condition_count)
            * log_ratio(cell_count, condition_count)
            for cell_count, _ in cells
            if cell_count > 0
        ]
        entropy_nat = math.fsum(terms)
        contribution_nat = (condition_count / total) * entropy_nat if total else 0.0
        rows.append(
            {
                "label": condition_label,
                "count": condition_count,
                "distinct_values": len(cells),
                "conditional_entropy": entropy_nat / divisor,
                "weight": (condition_count / total) if total else 0.0,
                "contribution": contribution_nat / divisor,
            }
        )
    rows.sort(key=lambda row: (-int(row["count"]), str(row["label"])))
    return rows
