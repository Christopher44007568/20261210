#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"
mkdir -p artifacts/validation

./run_tests.sh 2>&1 | tee artifacts/validation/run-tests.log
./scripts/run_sanitizers.sh
./scripts/run_benchmarks.sh
python3 scripts/make_acceptance_report.py

echo "All acceptance checks completed."
