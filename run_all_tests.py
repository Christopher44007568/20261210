#!/usr/bin/env python3
"""Run the full emdstats validation pipeline and write a JSON report.

Steps:
  1. stdlib unittest suite in ``tests/`` (works without pytest);
  2. independent ``acceptance.py`` audit (accuracy fuzz, shard order, edge
     cases, p99 latency and memory budget gates);
  3. collect ``artifacts/acceptance-report.json`` and summarize.

Writes ``artifacts/run-all-report.json`` and exits non-zero if anything fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)


def run_unit_tests() -> dict:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    elapsed = time.perf_counter() - started
    return {
        "successful": result.wasSuccessful(),
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "elapsed_seconds": round(elapsed, 3),
        "failure_details": [
            {"test": str(test), "traceback": traceback[-1200:]}
            for test, traceback in result.failures + result.errors
        ],
    }


def run_acceptance() -> dict:
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(ROOT / "acceptance.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    elapsed = time.perf_counter() - started
    (ARTIFACTS / "acceptance-run.log").write_text(
        proc.stdout + "\n[stderr]\n" + proc.stderr, encoding="utf-8")
    report_path = ARTIFACTS / "acceptance-report.json"
    report = {}
    if report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
    return {
        "returncode": proc.returncode,
        "elapsed_seconds": round(elapsed, 3),
        "passed": proc.returncode == 0 and report.get("status") == "pass",
        "report_status": report.get("status"),
        "summary": report.get("summary"),
        "checks_passed": report.get("summary", {}).get("checks_passed"),
        "checks_total": report.get("summary", {}).get("checks_total"),
        "tail": proc.stdout.strip().splitlines()[-12:],
        "stderr_tail": proc.stderr[-800:],
    }


def main() -> int:
    print("== emdstats unit tests ==")
    unit = run_unit_tests()
    print(f"unit tests: {unit['tests_run']} run, "
          f"{unit['failures']} failures, {unit['errors']} errors "
          f"({'OK' if unit['successful'] else 'FAILED'})")

    print("\n== emdstats acceptance audit ==")
    acceptance = run_acceptance()
    print(f"acceptance: rc={acceptance['returncode']} "
          f"checks={acceptance['checks_passed']}/{acceptance['checks_total']} "
          f"({'PASS' if acceptance['passed'] else 'FAIL'})")
    for line in acceptance["tail"]:
        print(line)

    overall = bool(unit["successful"] and acceptance["passed"])
    report = {
        "tool": "emdstats",
        "uid": "5-0145",
        "status": "pass" if overall else "fail",
        "unit_tests": unit,
        "acceptance": acceptance,
    }
    (ARTIFACTS / "run-all-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nOVERALL: {'PASS' if overall else 'FAIL'} "
          f"(report: {ARTIFACTS / 'run-all-report.json'})")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
