#!/usr/bin/env python3
"""Runnable quickstart for emdstats.

Demonstrates: direct distance on sample lists, weighted points, the
endpoint-mass trap, sharded merge with order independence, continuous
updates via EMDStats, and CLI-style JSON diagnostics.

Run: ``python3 examples/quickstart.py`` from the repository root.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import emdstats as emd  # noqa: E402


def main() -> None:
    # 1) Two empirical distributions as raw samples (duplicates allowed).
    result = emd.emd([0, 1, 1, 2], [0.5, 1.5, 2.5])
    print("basic EMD:", round(float(result), 6), "| engine:", result.engine)

    # 2) Weighted distributions and explicit zero-mass points.
    weighted = emd.emd(
        [0.0, 10.0, 5.0],
        [1.0, 9.0],
        weights_a=[1.0, 1.0, 0.0],   # the 5.0 row is zero mass -> ignored
        weights_b=[1.0, 1.0],
    )
    print("weighted EMD:", round(float(weighted), 6), weighted.status)

    # 3) The endpoint trap: equal means, but a tiny extreme mass matters.
    trap = emd.emd([0] * 999 + [1000], [1] * 1000)
    print("endpoint trap EMD:", float(trap), "(exact value 1.998; mean diff is 0)")

    # 4) Sharding: build per-shard summaries and merge in any order.
    samples_a = [((i * 1103515245 + 12345) % 1000) / 100.0 for i in range(20000)]
    samples_b = [((i * 22695477 + 1) % 1000) / 100.0 + 0.3 for i in range(20000)]
    shards_a = [emd.Distribution.from_shard(samples_a, i, 8) for i in range(8)]
    shards_b = [emd.Distribution.from_shard(samples_b, i, 8) for i in range(8)]
    forward = emd.merge_all(shards_a).emd(emd.merge_all(shards_b))
    reversed_order = emd.merge_all(list(reversed(shards_a))).emd(
        emd.merge_all(list(reversed(shards_b)))
    )
    bulk = emd.emd(samples_a, samples_b)
    print("sharded EMD:", round(float(forward), 6),
          "| reverse-order identical:", float(forward) == float(reversed_order),
          "| bulk match:", abs(float(forward) - float(bulk)) < 1e-12)

    # 5) Continuous updates with the pair tracker.
    tracker = emd.EMDStats()
    for index, value in enumerate(samples_a):
        tracker.add_a([value])
    for start in range(0, len(samples_b), 64):
        tracker.add_b(samples_b[start:start + 64])
    streamed = tracker.distance()
    print("streaming tracker EMD:", round(float(streamed), 6),
          "| status:", streamed.status, "| support:", streamed.support_a,
          streamed.support_b)

    print("\nAll quickstart checks completed.")


if __name__ == "__main__":
    main()
