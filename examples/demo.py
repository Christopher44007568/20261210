#!/usr/bin/env python3
"""End-to-end demo for paircorr using examples/sample.csv.

Run from the repository root::

    python3 examples/demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from paircorr import CorrelationAccumulator, run_shards  # noqa: E402
from paircorr.io import read_csv  # noqa: E402


def main() -> int:
    names, rows = read_csv(ROOT / "examples" / "sample.csv")
    print(f"loaded {len(rows)} rows, variables={names} (backend in use is automatic)")

    # 1) Incremental ingestion in arbitrary chunks (arrival order does not matter).
    acc = CorrelationAccumulator(names)
    for chunk in (rows[:4], rows[4:8], rows[8:]):
        acc.update_batch(chunk)
    report = acc.report()
    print("\nPairwise results (pairwise deletion; missing cells never zero-filled):")
    for pair in report.pairs():
        r = "null" if pair.correlation is None else f"{pair.correlation:+.6f}"
        print(f"  {pair.name_i:>13} ~ {pair.name_j:<13} n={pair.n:<3} r={r}  status={pair.status}")

    # 2) Shard the same rows into 3 independent summaries and merge canonically.
    shards = [rows[i::3] for i in range(3)]
    merged = CorrelationAccumulator(names)
    for shard_rows in shards:
        shard = CorrelationAccumulator(names)
        shard.update_batch(shard_rows)
        merged.merge(shard)
    merged_report = merged.report()
    max_diff = max(
        abs(report.correlations[i][j] - merged_report.correlations[i][j])
        for i in range(len(names)) for j in range(i + 1, len(names))
    )
    print(f"\n3-shard merge vs streaming: max |r difference| = {max_diff:.3e}")

    # 3) Real multi-process workers.
    worker_report = run_shards(rows, names, workers=2, shard_count=4)
    worker_diff = max(
        abs(report.correlations[i][j] - worker_report.correlations[i][j])
        for i in range(len(names)) for j in range(i + 1, len(names))
    )
    print(f"2-worker/4-shard run vs streaming: max |r difference| = {worker_diff:.3e}")

    # 4) Explicit status for an undefined pair.
    edge = CorrelationAccumulator(["stable", "varied"]).update_batch(
        [[1.0, 10.0], [1.0, 20.0], [1.0, 30.0], [1.0, 40.0]]
    ).report()
    edge_pair = edge.pair("stable", "varied")
    print(f"\nzero-variance example: status={edge_pair.status}, correlation={edge_pair.correlation}")

    print("\nFull JSON report (null for undefined correlations):")
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False)[:2400] + "\n...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
