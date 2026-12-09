#!/usr/bin/env python3
"""Minimal end-to-end demo: four shards -> order-independent merge ->
immutable snapshot -> entropy / mutual information / conditional terms.

Run:  python3 examples/demo.py
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from infostat import InformationStats, merge_shards  # noqa: E402


def main() -> int:
    rng = random.Random(20261210)
    shards = [InformationStats(name=f"shard-{i}") for i in range(4)]

    # Each shard sees part of a stream with a hidden dependence between X and Y,
    # plus a few missing and rare records.
    for shard in shards:
        for _ in range(5000):
            x = rng.randrange(8)
            if rng.random() < 0.8:
                y = (x + rng.choice((0, 0, 1))) % 6
            else:
                y = rng.randrange(6)
            roll = rng.random()
            if roll < 0.004:
                shard.update(None, y)          # missing X
            elif roll < 0.008:
                shard.update(x, None)          # missing Y
            else:
                shard.update(x, y)
        shard.update("rare-x", "rare-y")       # a singleton rare category

    merged = merge_shards(shards)
    snapshot = merged.snapshot()                # published, immutable
    report = snapshot.report()

    print("== Merged report (natural logs) ==")
    print(f"  observations (joint) : {report.total}")
    print(f"  missing records       : {report.missing_total} "
          f"(x={report.missing_x}, y={report.missing_y}, both={report.missing_both})")
    print(f"  distinct categories   : X={report.distinct_x}, Y={report.distinct_y}, "
          f"pairs={report.distinct_pairs}")
    print(f"  H(X)                  : {report.entropy_x:.12f} nats "
          f"(max {report.max_entropy_x:.6f})")
    print(f"  H(Y)                  : {report.entropy_y:.12f} nats "
          f"(max {report.max_entropy_y:.6f})")
    print(f"  H(X,Y)                : {report.entropy_joint:.12f} nats "
          f"(max {report.max_entropy_joint:.6f})")
    print(f"  I(X;Y)                : {report.mutual_information:.12f} nats")
    print(f"  H(X|Y)                : {report.conditional_entropy_x_given_y:.12f} nats")
    print(f"  H(Y|X)                : {report.conditional_entropy_y_given_x:.12f} nats")
    print(f"  identity residual     : {report.consistency_residual:.2e}")

    print("\n== Top conditions by count (H(X|Y=y)) ==")
    for row in snapshot.conditional_breakdown("y")[:5]:
        print(f"  y={row['label']!r:>10}  n={row['count']:>6}  "
              f"H(X|Y=y)={float(row['conditional_entropy']):.10f}")

    # Publishing a snapshot, then adding new categories cannot change it.
    frozen_value = snapshot.report().entropy_joint
    merged.update("brand-new", "brand-new")
    assert snapshot.report().entropy_joint == frozen_value
    print(f"\nSnapshot frozen at H(X,Y)={frozen_value:.12f}; "
          f"live collector now has {merged.category_count()} pairs "
          f"but the snapshot still reports {snapshot.report().distinct_pairs} pairs.")
    print("\nDemo OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
