#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

make clean
make all
make test
tests/integration.sh

if grep -nE '\b(malloc|calloc|realloc|free)[[:space:]]*\(' \
    src/crc32c.c include/crc32c_stream.h; then
    echo "error: CRC core/header must remain allocation-free" >&2
    exit 1
fi

make example
./build/stream_example

mkdir -p artifacts
./build/bench_crc32c \
    --bytes 268435456 \
    --iterations 5 \
    --required-gbps 5.0 \
    --json artifacts/benchmark.json

./build/bench_crc32c \
    --pattern all \
    --bytes 67108864 \
    --iterations 3 \
    --required-gbps 0 \
    --json artifacts/stress-benchmark.json

python3 tests/reference_check.py
scripts/memory_report.sh

echo "All CRC32C stream checks passed."
