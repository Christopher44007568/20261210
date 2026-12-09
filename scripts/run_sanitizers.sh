#!/usr/bin/env bash
# Sanitizer checks for the paged index.
#   * ASan + UBSan on the core correctness suite and the fast concurrency suite
#   * TSan on the fast concurrency suite (uses setarch -R on WSL2 if the
#     runtime aborts with "unexpected memory mapping").
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts/logs

CXX="${CXX:-g++}"
SAN_FLAGS="-std=c++17 -Wall -Wextra -Wpedantic -Wshadow -O1 -g -fno-omit-frame-pointer"

echo "== ASan/UBSan: test_core =="
make build/test_core_asan
ASAN_OPTIONS="detect_leaks=0:halt_on_error=1" ./build/test_core_asan \
    2>&1 | tee artifacts/logs/asan-core.log

echo "== ASan/UBSan: test_concurrency (fast) =="
$CXX $SAN_FLAGS -fsanitize=address,undefined -pthread -Iinclude -Itests \
    tests/test_concurrency.cpp src/paged_index.cpp -o build/test_concurrency_asan
ASAN_OPTIONS="detect_leaks=0:halt_on_error=1" PI_STRESS_FAST=1 \
    ./build/test_concurrency_asan 2>&1 | tee artifacts/logs/asan-concurrency.log

echo "== TSan: test_concurrency (fast) =="
TSAN_LIB="$(g++ -print-file-name=libtsan.a 2>/dev/null || true)"
if [[ -z "$TSAN_LIB" || "$TSAN_LIB" == "libtsan.a" ]]; then
    TSAN_LIB="/home/hj/.local/gpp13/usr/lib/gcc/x86_64-linux-gnu/13/libtsan.a"
fi
$CXX $SAN_FLAGS -fsanitize=thread -pthread -Iinclude -Itests \
    tests/test_concurrency.cpp src/paged_index.cpp -o build/test_concurrency_tsan \
    "$TSAN_LIB" -ldl -lm

# setarch -R disables ASLR, which avoids the TSan "unexpected memory mapping"
# abort seen on some WSL2 kernels; it is harmless on ordinary Linux.
PI_STRESS_FAST=1 TSAN_OPTIONS="halt_on_error=1" \
    setarch "$(uname -m)" -R ./build/test_concurrency_tsan \
    2>&1 | tee artifacts/logs/tsan-concurrency.log

echo "Sanitizer stages completed."
