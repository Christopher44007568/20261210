#!/usr/bin/env python3
"""Deterministic quickstart for the psi PSI component.

Builds a small credit-risk-style multi-feature dataset, fits dynamic quantile
bins on the baseline, feeds the current period in several shuffled-order
batches, and writes ``examples/sample-report.json``.

Run::

    python3 examples/quickstart.py
"""

from __future__ import annotations
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from psi import PSI  # noqa: E402


def build_dataset(seed: int = 20261210) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    rng = random.Random(seed)
    n = 4000
    baseline = {
        # Dynamic quantile bins: a mildly skewed numeric feature.
        "age": [max(18.0, rng.gauss(34.0, 7.0)) for _ in range(n)],
        "credit_score": [rng.gauss(660.0, 55.0) for _ in range(n)],
        # Fixed business edges with boundary samples.
        "debt_ratio": [rng.choice([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
                      if i % 4 == 0 else rng.random()
                      for i in range(n)],
        # Constant feature: all reference values identical.
        "product_line": [7.0] * n,
    }
    current = {
        "age": [max(18.0, rng.gauss(39.0, 8.5)) for _ in range(n)],
        "credit_score": [rng.gauss(662.0, 58.0) for _ in range(n)],
        "debt_ratio": [min(1.2, max(0.0, rng.random() * 1.15)) for _ in range(n)],
        "product_line": [7.0 if i % 200 else 8.0 for i in range(n)],
    }
    return baseline, current


def main() -> int:
    baseline, current = build_dataset()

    from psi import BinScheme

    # Fixed business binning for debt_ratio: cuts at 0.2/0.4/0.6/0.8 (K=5);
    # values outside the range are absorbed by the open tail bins.
    schemes = {"debt_ratio": BinScheme.fixed([0.2, 0.4, 0.6, 0.8], n_bins=5,
                                             name="debt_ratio_business")}
    monitor = PSI(n_bins=10, strategy="quantile", schemes=schemes)
    monitor.fit_baseline(baseline)

    # Current period arrives in 16 batches; feed them in a permuted order to
    # demonstrate order-independent merging.
    indices = list(range(0, len(next(iter(current.values()))), 250))
    order = list(range(len(indices)))
    random.Random(99).shuffle(order)
    for batch_index in order:
        start = indices[batch_index]
        end = indices[batch_index + 1] if batch_index + 1 < len(indices) else len(
            next(iter(current.values()))
        )
        batch = {name: values[start:end] for name, values in current.items()}
        monitor.update_current(batch)

    report = monitor.report(aggregation="max")
    output = ROOT / "examples" / "sample-report.json"
    output.write_text(report.to_json(indent=2) + "\n", encoding="utf-8")

    print(f"report written to {output}")
    print(f"overall level: {report.level} (mean={report.psi_mean:.4f}, "
          f"max={report.psi_max:.4f}, rms={report.psi_rms:.4f})")
    for feature in report.features:
        print(
            f"  {feature.name:14s} psi={feature.psi: .6f} level={feature.level:9s} "
            f"empty_bins={feature.empty_bin_indices}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
