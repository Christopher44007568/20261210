#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1

if [[ "${KSDIFF_SKIP_BUILD:-0}" != "1" ]]; then
    echo "=========================================================="
    echo "== build C++17 exact radix engine"
    echo "=========================================================="
    bash "$ROOT/build.sh"
fi

echo "=========================================================="
echo "== compile Python sources"
echo "=========================================================="
python3 -m compileall -q ksdiff tests bench examples

echo "=========================================================="
echo "== unittest parity / edge / chunk contract"
echo "=========================================================="
python3 -m unittest discover -s tests -p 'test_*.py' -v

echo "=========================================================="
echo "== memory contract (compact slots <= 1.5x two samples)"
echo "=========================================================="
python3 bench/memory_check.py --strict \
    --n-each "${KSDIFF_MEM_N:-2000000}" \
    --output artifacts/memory-report.json

echo "=========================================================="
echo "== 4x performance gate vs ordinary full sort"
echo "=========================================================="
python3 bench/benchmark.py --strict \
    --n-each "${KSDIFF_BENCH_N:-1000000}" \
    --repeats "${KSDIFF_BENCH_REPEATS:-9}" \
    --output artifacts/benchmark-report.json

if [[ "${KSDIFF_FULL:-0}" == "1" ]]; then
    echo "=========================================================="
    echo "== full-scale optional checks (10M + 5M per group)"
    echo "=========================================================="
    python3 bench/memory_check.py --strict --n-each 10000000 \
        --output artifacts/memory-report-10m.json
    python3 bench/benchmark.py --strict --n-each 5000000 --repeats 3 \
        --output artifacts/benchmark-report-5m.json
fi

echo "ALL KSDIFF CHECKS PASSED"
