"""Scenario-level acceptance checks with a JSON report."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from . import backend_name
from .estimator import StreamingPeriodEstimator, batch_estimate
from .scenarios import standard_scenarios


CONFIDENCE_RANK = {"unknown": 0, "low": 1, "medium": 2, "high": 3}


def _chunk_estimate(values: list[float | None], chunk_size: int) -> Any:
    estimator = StreamingPeriodEstimator(window_size=8192, max_lag=512)
    for start in range(0, len(values), chunk_size):
        estimator.feed(values[start : start + chunk_size])
    return estimator.estimate()


def run_acceptance() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    started = time.perf_counter()

    for scenario in standard_scenarios():
        batch = batch_estimate(scenario.values, max_lag=512)
        chunked = _chunk_estimate(scenario.values, 37)
        if scenario.require_detection:
            period_ok = batch.lag is not None and abs(batch.lag - scenario.expected_period) <= 1
            confidence_ok = CONFIDENCE_RANK[batch.confidence] >= CONFIDENCE_RANK[scenario.min_confidence]
        else:
            period_ok = batch.lag is None
            confidence_ok = batch.confidence == scenario.min_confidence
        chunk_ok = (
            chunked.lag == batch.lag
            and chunked.confidence == batch.confidence
            and (batch.correlation is None or abs(chunked.correlation - batch.correlation) < 1e-12)
        )
        scale_results = []
        for scale in (1e-9, 1e-3, 1e3, 1e9, -2.0):
            scaled = [None if value is None else value * scale for value in scenario.values]
            scaled_result = batch_estimate(scaled, max_lag=512)
            scale_ok = (
                scaled_result.lag == batch.lag
                and scaled_result.confidence == batch.confidence
                and (
                    batch.correlation is None
                    or abs(scaled_result.correlation - batch.correlation) < 1e-7
                )
            )
            scale_results.append({"scale": scale, "ok": scale_ok, "lag": scaled_result.lag})
        ok = period_ok and confidence_ok and chunk_ok and all(item["ok"] for item in scale_results)
        checks.append(
            {
                "scenario": scenario.name,
                "expected_period": scenario.expected_period,
                "batch_lag": batch.lag,
                "batch_period": batch.period,
                "correlation": batch.correlation,
                "confidence": batch.confidence,
                "chunk_lag": chunked.lag,
                "chunk_confidence": chunked.confidence,
                "period_ok": period_ok,
                "confidence_ok": confidence_ok,
                "chunk_equivalence_ok": chunk_ok,
                "scale_invariance_ok": all(item["ok"] for item in scale_results),
                "scale_checks": scale_results,
                "ok": ok,
            }
        )

    memory_estimator = StreamingPeriodEstimator(window_size=1024, max_lag=128)
    initial_bytes = memory_estimator.state_bytes()
    for i in range(120_000):
        memory_estimator.update(math.sin(i / 17.0))
    later_bytes = memory_estimator.state_bytes()
    memory_ok = initial_bytes == later_bytes == 1024 * 8 + 1024

    report = {
        "component": "stream-autocorrelation",
        "backend": backend_name(),
        "elapsed_seconds": time.perf_counter() - started,
        "all_ok": all(check["ok"] for check in checks) and memory_ok,
        "memory": {
            "window_size": 1024,
            "state_bytes_after_warmup": initial_bytes,
            "state_bytes_after_120k_updates": later_bytes,
            "fixed_memory_ok": memory_ok,
        },
        "checks": checks,
    }
    return report


def main() -> int:
    report = run_acceptance()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    output = Path("artifacts/acceptance-report.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text + "\n", encoding="utf-8")
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
