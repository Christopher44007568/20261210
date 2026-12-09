"""High-precision reference oracle used by the test suite and acceptance.

Everything here is computed with :mod:`decimal` at 70 digits from the exact
integer counts, independently of the float64 implementation in
:mod:`infostat.mathcore`.  It is the yardstick for the ``1e-10`` accuracy
contract; it is not part of the hot update path.
"""

from __future__ import annotations

from decimal import Decimal, getcontext
from typing import Any, Mapping

from .snapshot import Snapshot

getcontext().prec = 70

D = Decimal


def decimal_metrics(
    joint: Mapping[tuple[object, object], int],
    marginal_x: Mapping[object, int] | None = None,
    marginal_y: Mapping[object, int] | None = None,
) -> dict[str, Decimal]:
    """Return all headline quantities as high-precision ``Decimal`` values."""
    marginal_x = dict(marginal_x or {})
    marginal_y = dict(marginal_y or {})
    if not marginal_x:
        for (x, _y), count in joint.items():
            marginal_x[x] = marginal_x.get(x, 0) + count
    if not marginal_y:
        for (_x, y), count in joint.items():
            marginal_y[y] = marginal_y.get(y, 0) + count

    total = D(sum(joint.values()))
    if total == 0:
        zero = D(0)
        return {
            "total": zero,
            "entropy_x": zero,
            "entropy_y": zero,
            "entropy_joint": zero,
            "mutual_information": zero,
            "conditional_x_given_y": zero,
            "conditional_y_given_x": zero,
        }

    def entropy(counts: Mapping[object, int]) -> Decimal:
        acc = D(0)
        for count in counts.values():
            if count <= 0:
                continue
            probability = D(count) / total
            acc += -probability * (D(count) / total).ln()
        return acc

    entropy_x = entropy(marginal_x)
    entropy_y = entropy(marginal_y)
    entropy_joint = entropy(joint)

    mi = D(0)
    h_x_given_y = D(0)
    h_y_given_x = D(0)
    for (x, y), joint_count in joint.items():
        if joint_count <= 0:
            continue
        probability = D(joint_count) / total
        count_x = marginal_x[x]
        count_y = marginal_y[y]
        mi += probability * (
            total * D(joint_count) / (D(count_x) * D(count_y))
        ).ln()
        h_x_given_y += probability * (D(count_y) / D(joint_count)).ln()
        h_y_given_x += probability * (D(count_x) / D(joint_count)).ln()

    return {
        "total": total,
        "entropy_x": entropy_x,
        "entropy_y": entropy_y,
        "entropy_joint": entropy_joint,
        "mutual_information": mi,
        "conditional_x_given_y": h_x_given_y,
        "conditional_y_given_x": h_y_given_x,
    }


def snapshot_decimal_metrics(snapshot: Snapshot) -> dict[str, Decimal]:
    return decimal_metrics(snapshot.joint, snapshot.marginal_x, snapshot.marginal_y)


def max_abs_error(snapshot: Snapshot) -> dict[str, float]:
    """Compare a snapshot's float report against the Decimal oracle (nats)."""
    reference = snapshot_decimal_metrics(snapshot)
    report = snapshot.report()
    pairs = {
        "entropy_x": (report.entropy_x, reference["entropy_x"]),
        "entropy_y": (report.entropy_y, reference["entropy_y"]),
        "entropy_joint": (report.entropy_joint, reference["entropy_joint"]),
        "mutual_information": (report.mutual_information, reference["mutual_information"]),
        "conditional_x_given_y": (
            report.conditional_entropy_x_given_y,
            reference["conditional_x_given_y"],
        ),
        "conditional_y_given_x": (
            report.conditional_entropy_y_given_x,
            reference["conditional_y_given_x"],
        ),
    }
    return {name: abs(float(value) - float(expected)) for name, (value, expected) in pairs.items()}


def compare_report_to_decimal(
    snapshot: Snapshot, tolerance: float = 1e-10
) -> tuple[bool, dict[str, float]]:
    errors = max_abs_error(snapshot)
    return all(error <= tolerance for error in errors.values()), errors


def decimal_report_dict(snapshot: Snapshot) -> dict[str, Any]:
    """JSON-friendly high-precision values (strings preserve all digits)."""
    return {name: str(value) for name, value in snapshot_decimal_metrics(snapshot).items()}
