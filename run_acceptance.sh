#!/usr/bin/env bash
# One-command acceptance: build -> correctness matrix -> performance/memory
# gates -> Python ctypes contract tests. Writes JSON reports under artifacts/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
mkdir -p artifacts

echo "=============================================================="
echo " 1/4 build"
echo "=============================================================="
./build.sh

echo "=============================================================="
echo " 2/4 C++ correctness / contract acceptance"
echo "=============================================================="
./build/conv2d_acceptance --report artifacts/acceptance-report.json

echo "=============================================================="
echo " 3/4 performance (6x pointwise) and memory (<30% overhead)"
echo "=============================================================="
./build/conv2d_bench --json artifacts/benchmark-report.json

echo "=============================================================="
echo " 4/4 Python ctypes wrapper tests (stdlib only)"
echo "=============================================================="
PYTHONPATH="$ROOT/python" python3 -m unittest discover -s python/tests -v

echo "=============================================================="
echo " ALL ACCEPTANCE STAGES PASSED"
echo " reports:"
echo "   artifacts/acceptance-report.json"
echo "   artifacts/benchmark-report.json"
echo "=============================================================="
