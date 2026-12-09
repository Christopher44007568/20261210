#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

./scripts/build.sh
mkdir -p artifacts

BYTES="${BASE64_BENCH_BYTES:-67108864}"
RUNS="${BASE64_BENCH_RUNS:-7}"

echo "== standard Base64 throughput =="
./target/release/base64-bench \
  --bytes "$BYTES" \
  --runs "$RUNS" \
  --warmup 2 \
  --variant standard \
  --json artifacts/benchmark-report.json \
  --assert-gate

echo "== URL-safe Base64 throughput =="
./target/release/base64-bench \
  --bytes "$BYTES" \
  --runs "$RUNS" \
  --warmup 2 \
  --variant url \
  --json artifacts/benchmark-url-report.json \
  --assert-gate
