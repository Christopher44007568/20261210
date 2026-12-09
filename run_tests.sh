#!/usr/bin/env bash
# One-command verification for the editbatch delivery:
#   1. build the C++ shared library with the system C++ compiler
#   2. run the zero-dependency unittest suite (parity + edge cases + API)
#   3. run the memory-contract check
#   4. run the 15x performance gate against the naive pure-Python DP
#
# Environment:
#   EDITBATCH_SKIP_BUILD=1  reuse an existing build/libeditbatch.so
#   EDITBATCH_BENCH_FULL=1  run the heavier benchmark workloads
#   EDITBATCH_SKIP_BENCH=1  skip the benchmark step
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1

if [[ "${EDITBATCH_SKIP_BUILD:-0}" != "1" ]]; then
    bash "$ROOT/build.sh"
fi

echo "=========================================================="
echo "== unit / parity / edge-case tests (python3 -m unittest)"
echo "=========================================================="
python3 -m unittest discover -s tests -v

echo "=========================================================="
echo "== memory contract check"
echo "=========================================================="
python3 bench/memory_check.py

if [[ "${EDITBATCH_SKIP_BENCH:-0}" != "1" ]]; then
    echo "=========================================================="
    echo "== performance gate (C++/ctypes vs naive Python DP, 15x)"
    echo "=========================================================="
    BENCH_ARGS=(bench/benchmark.py --strict)
    if [[ "${EDITBATCH_BENCH_FULL:-0}" == "1" ]]; then
        BENCH_ARGS+=(--full)
    fi
    python3 "${BENCH_ARGS[@]}"
fi

echo "=========================================================="
echo "ALL CHECKS PASSED"
echo "=========================================================="
