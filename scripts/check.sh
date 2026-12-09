#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts

echo "==> Build and run C differential/error tests"
make clean
make all
make test

echo "==> Run CLI black-box chunk matrix"
python3 -m unittest discover -s tests -p 'test_cli*.py' -v

echo "==> Run AddressSanitizer + UndefinedBehaviorSanitizer tests"
make sanitize

echo "==> Run throughput and workspace gate"
make bench BENCH_BYTES=67108864 BENCH_REPEATS=3 BENCH_MIN_MB_S=300 \
  2>&1 | tee artifacts/benchmark.txt

echo "==> All acceptance checks passed"
