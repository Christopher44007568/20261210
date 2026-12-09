#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts/validation

echo "== compile =="
python3 -m compileall -q permutation_tester tests acceptance.py

echo "== unit tests =="
python3 run_all_tests.py 2>&1 | tee artifacts/validation/unittest.log

echo "== acceptance gates =="
python3 acceptance.py 2>&1 | tee artifacts/validation/acceptance.log

echo "== benchmark gates =="
python3 -m permutation_tester.benchmark --check --output artifacts/benchmark_report.json \
  2>&1 | tee artifacts/validation/benchmark.log

echo "ALL CHECKS PASSED"
