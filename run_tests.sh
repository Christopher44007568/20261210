#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

CXX="${CXX:-g++}"
MAKE="${MAKE:-make}"

"$MAKE" -j"$(nproc)" CXX="$CXX" all
./build/test_validator
python3 -m unittest discover -s tests -p 'test_*.py' -v

echo "run_tests: OK"
