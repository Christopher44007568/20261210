#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CXX_BIN="${CXX:-g++}"
BUILD_DIR="$ROOT_DIR/build"
LOG_DIR="$ROOT_DIR/artifacts/validation"
mkdir -p "$BUILD_DIR" "$LOG_DIR"

COMMON_FLAGS=(-std=c++17 -O1 -g -fno-omit-frame-pointer -Wall -Wextra -Wpedantic -pthread -I"$ROOT_DIR/include")

"$CXX_BIN" "${COMMON_FLAGS[@]}" -fsanitize=address,undefined \
  "$ROOT_DIR/tests/test_stable_partition.cpp" \
  -o "$BUILD_DIR/test_stable_partition_asan"
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 \
  "$BUILD_DIR/test_stable_partition_asan" 2>&1 | tee "$LOG_DIR/asan.log"

"$CXX_BIN" "${COMMON_FLAGS[@]}" -fsanitize=thread \
  "$ROOT_DIR/tests/test_stable_partition.cpp" \
  -o "$BUILD_DIR/test_stable_partition_tsan" -ltsan

TSAN_RUN=("$BUILD_DIR/test_stable_partition_tsan")
if command -v setarch >/dev/null 2>&1; then
  TSAN_RUN=(setarch "$(uname -m)" -R env TSAN_OPTIONS=halt_on_error=1:second_deadlock_stack=1 \
    "$BUILD_DIR/test_stable_partition_tsan")
else
  export TSAN_OPTIONS=halt_on_error=1:second_deadlock_stack=1
fi
"${TSAN_RUN[@]}" 2>&1 | tee "$LOG_DIR/tsan.log"

echo "Sanitizer checks passed: $LOG_DIR/asan.log, $LOG_DIR/tsan.log"
