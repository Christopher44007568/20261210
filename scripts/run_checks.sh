#!/usr/bin/env bash
# One-command verification: native build, unit tests, acceptance gates, benchmark.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts

PY="${PYTHON:-python3}"

echo "== [1/4] build native core =="
bash scripts/build_native.sh

echo "== [2/4] unit tests (63) =="
"$PY" run_all_tests.py 2>&1 | tee artifacts/unittest.log

echo "== [3/4] acceptance gates =="
"$PY" -u acceptance.py 2>&1 | tee artifacts/acceptance.log

echo "== [4/4] benchmark gates =="
"$PY" -m paircorr.benchmark --check 2>&1 | tee artifacts/benchmark.log

echo "ALL CHECKS PASSED"
