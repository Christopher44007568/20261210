#!/usr/bin/env bash
# One-command verification for the infostat library.
# Runs the zero-dependency unittest suite, the end-to-end acceptance harness
# (accuracy vs a 70-digit Decimal oracle, merge order, snapshots, edge cases,
# storage growth, CLI) and the 5M updates/s throughput gate.
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p artifacts/validation

PYTHON="${PYTHON:-python3}"

echo "=========================================================="
echo " infostat checks  ($("$PYTHON" --version 2>&1), $(uname -s -r))"
echo "=========================================================="

echo "[1/3] Unit tests (stdlib unittest)"
"$PYTHON" -m unittest discover -s tests -p 'test_*.py' -v 2>&1 | tee artifacts/validation/unittest.log

echo "[2/3] Acceptance harness -> artifacts/acceptance_report.json"
"$PYTHON" acceptance.py 2>&1 | tee artifacts/validation/acceptance.log

echo "[3/3] Throughput gate (>= 5,000,000 updates/s, public update API)"
"$PYTHON" -m infostat.benchmark --check --n 3000000 --reps 5 \
  --json artifacts/benchmark_report.json 2>&1 | tee artifacts/validation/benchmark.log

echo "=========================================================="
echo " ALL CHECKS PASSED"
echo "  reports: artifacts/acceptance_report.json"
echo "           artifacts/benchmark_report.json"
echo "           artifacts/validation/*.log"
echo "=========================================================="
