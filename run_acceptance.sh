#!/usr/bin/env bash
# One-command acceptance for the ordered paged key-value index.
#
# Stages: clean build -> C++ correctness/differential -> concurrency stress ->
# C ABI contract -> Python ctypes tests -> p99/resource gate -> capacity matrix
# -> CLI smoke -> JSON report.
#
# Optional: PI_RUN_SANITIZERS=1 additionally runs ASan/UBSan and TSan
# (see scripts/run_sanitizers.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
mkdir -p artifacts/logs

log() { printf '\n========== %s ==========\n' "$*"; }

log "1/8 clean build (C++17, zero third-party deps)"
make clean
make -j"$(nproc)" all 2>&1 | tee artifacts/logs/build.log

log "2/8 C++ correctness, structure invariants and randomized differential tests"
./build/test_core 2>&1 | tee artifacts/logs/test-core.log

log "3/8 concurrency stress (updaters + scanners + concurrent verifier)"
timeout 240 ./build/test_concurrency 2>&1 | tee artifacts/logs/test-concurrency.log

log "4/8 C ABI contract tests"
./build/test_c_api 2>&1 | tee artifacts/logs/test-c-api.log

log "5/8 Python ctypes wrapper tests (stdlib only)"
PYTHONPATH="$ROOT/python" python3 -m unittest discover -s python/tests -v \
    2>&1 | tee artifacts/logs/python-tests.log

log "6/8 performance gate: 100k requests p99 < 200 us and resource <= 2.5x"
./build/bench_p99 \
    --capacity 8 --requests 100000 --build 120000 --seed 20261210 \
    --json artifacts/benchmark-report.json \
    2>&1 | tee artifacts/logs/benchmark.log

log "7/8 very-small-page capacity matrix (2/4/8/16)"
./build/bench_p99 --matrix --requests 100000 --build 120000 \
    --json artifacts/capacity-matrix.json \
    2>&1 | tee artifacts/logs/capacity-matrix.log

log "8/8 CLI smoke and acceptance report"
./build/pi_cli demo --cap 8 --n 20000 2>&1 | tee artifacts/logs/cli-demo.log
python3 scripts/acceptance_report.py \
    --bench artifacts/benchmark-report.json \
    --matrix artifacts/capacity-matrix.json \
    --output artifacts/acceptance-report.json

if [[ "${PI_RUN_SANITIZERS:-0}" == "1" ]]; then
    log "optional sanitizer stage (ASan/UBSan + TSan)"
    ./scripts/run_sanitizers.sh 2>&1 | tee artifacts/logs/sanitizers.log
fi

echo
echo "=============================================================="
echo " ACCEPTANCE PASSED"
echo " reports:"
echo "   artifacts/acceptance-report.json"
echo "   artifacts/benchmark-report.json"
echo "   artifacts/capacity-matrix.json"
echo " logs:"
echo "   artifacts/logs/"
echo "=============================================================="
