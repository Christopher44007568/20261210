#!/usr/bin/env python3
"""Run unit tests and the LOO correctness/performance acceptance audit."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from loo_residual.benchmark import run_benchmark  # noqa: E402


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)

    benchmark = run_benchmark()
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "benchmark-report.json").write_text(
        json.dumps(benchmark, ensure_ascii=False, indent=2, allow_nan=True) + "\n",
        encoding="utf-8",
    )
    acceptance = {
        "unit_tests": {
            "successful": result.wasSuccessful(),
            "tests_run": result.testsRun,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
        },
        "benchmark": benchmark,
        "passed": result.wasSuccessful() and bool(benchmark["passed"]),
    }
    (artifacts / "acceptance-report.json").write_text(
        json.dumps(acceptance, ensure_ascii=False, indent=2, allow_nan=True) + "\n",
        encoding="utf-8",
    )

    print("\n=== Acceptance summary ===")
    print(
        f"unit tests: {result.testsRun} run, "
        f"{len(result.failures)} failures, {len(result.errors)} errors"
    )
    for name, passed in benchmark["checks"].items():
        print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    latency = benchmark["latency"]
    print(
        "single-update p99: "
        f"{latency['single_update_p99_ms']:.4f} ms "
        f"(limit {latency['latency_limit_ms']:.1f} ms)"
    )
    print(f"acceptance passed: {acceptance['passed']}")
    print(f"report: {artifacts / 'acceptance-report.json'}")
    return 0 if acceptance["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
