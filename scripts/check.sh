#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p build artifacts

CXX="${CXX:-g++}"
NPROC="$(nproc 2>/dev/null || echo 4)"

echo "== build =="
make -j"$NPROC" CXX="$CXX" all

echo "== C++ regression tests =="
./build/test_validator

echo "== Python CLI contract tests =="
python3 -m unittest discover -s tests -p 'test_*.py' -v

echo "== chunk/WABT differential =="
python3 tools/differential_check.py

echo "== AddressSanitizer + UndefinedBehaviorSanitizer =="
"$CXX" -std=c++17 -O1 -g -fsanitize=address,undefined \
  -fno-omit-frame-pointer -Iinclude \
  src/wasm_validator.cpp src/sections.cpp src/function_body.cpp \
  tests/test_validator.cpp -o build/test_validator_asan
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 \
UBSAN_OPTIONS=print_stacktrace=1 \
./build/test_validator_asan

echo "== throughput and memory gate =="
./build/wasmflow-bench \
  --functions 21000 --instr 1024 \
  --chunk 65536 --runs 5 \
  --report artifacts/benchmark-report.json
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path("artifacts/benchmark-report.json").read_text())
assert report["throughput_pass"] is True, report
assert report["memory_pass"] is True, report
assert report["best_mb_per_s_decimal"] > 120.0, report
assert report["parser_workset_ratio"] <= 1.25, report
print(
    "GATE OK best=%.2f MB/s parser_ratio=%.4f module=%d"
    % (
        report["best_mb_per_s_decimal"],
        report["parser_workset_ratio"],
        report["module_bytes"],
    )
)
PY

echo "scripts/check.sh: ALL CHECKS PASSED"
