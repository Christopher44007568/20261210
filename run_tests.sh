#!/usr/bin/env bash
# One-command verification for multiscan:
#   1. build the C11 shared library, CLI and benchmark (zero dependencies)
#   2. run the Python unittest suite (differential parity vs the naive
#      per-pattern reference, dynamic updates, boundaries, CLI)
#   3. enforce the index-memory contract (<= 1.5x pattern text)
#   4. run the 2 GB/s throughput gate with tail-marker verification
#
# Environment:
#   MULTISCAN_SKIP_BUILD=1   reuse build/ artifacts
#   MULTISCAN_BENCH_QUICK=1  smaller/faster benchmark workload
#   MULTISCAN_SKIP_BENCH=1   skip the throughput gate
#   MULTISCAN_MIN_GBPS=2.0   throughput threshold
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/python${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1

if [[ "${MULTISCAN_SKIP_BUILD:-0}" != "1" ]]; then
    echo "=========================================================="
    echo "== build (C11, -O3, zero third-party dependencies)       =="
    echo "=========================================================="
    make clean
    make all
fi

echo "=========================================================="
echo "== unit / parity / dynamic / boundary / CLI tests         =="
echo "=========================================================="
python3 -m unittest discover -s tests -v

echo "=========================================================="
echo "== memory contract: index_bytes <= 1.5 * pattern_text     =="
echo "=========================================================="
python3 bench/memory_check.py

if [[ "${MULTISCAN_SKIP_BENCH:-0}" != "1" ]]; then
    echo "=========================================================="
    echo "== throughput gate (>= ${MULTISCAN_MIN_GBPS:-2.0} GB/s)   =="
    echo "=========================================================="
    python3 bench/bench.py
fi

echo "=========================================================="
echo "ALL CHECKS PASSED"
echo "Artifacts: bench/results/benchmark.json bench/results/memory.json"
echo "=========================================================="
