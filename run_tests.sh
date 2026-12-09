#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

mkdir -p artifacts

echo "== build =="
make all

echo "== correctness tests =="
make test 2>&1 | tee artifacts/test.log

echo "== AddressSanitizer/UBSan =="
make asan 2>&1 | tee artifacts/asan.log

echo "== throughput and memory gate =="
make bench 2>&1 | tee artifacts/bench.log

echo "ALL PGFRAME ACCEPTANCE STAGES PASSED"
echo "report: artifacts/benchmark-report.json"
