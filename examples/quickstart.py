#!/usr/bin/env python3
"""Run a small deterministic streaming period-estimation demo."""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stream_autocorrelation import StreamingPeriodEstimator


def main() -> int:
    period = 24
    estimator = StreamingPeriodEstimator(window_size=4096, max_lag=512)

    for index in range(4096):
        value = (
            0.8 * math.sin(2.0 * math.pi * index / period)
            + 0.05 * math.sin(index * 1.913)
        )
        estimator.update(value)

    result = estimator.estimate()
    print("period:", result.lag, f"refined={result.period:.4f}")
    print("correlation:", round(result.correlation, 6))
    print("confidence:", result.confidence, f"score={result.confidence_score:.3f}")
    print("status:", result.status, "confirmed:", result.confirmed)
    print("backend:", result.backend)
    return 0 if result.lag == period and result.confidence == "high" else 1


if __name__ == "__main__":
    raise SystemExit(main())
