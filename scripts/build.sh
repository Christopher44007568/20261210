#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CXX_BIN="${CXX:-g++}"
BUILD_DIR="$ROOT_DIR/build"
mkdir -p "$BUILD_DIR"

COMMON_FLAGS=(-std=c++17 -Wall -Wextra -Wpedantic -pthread -I"$ROOT_DIR/include")
RELEASE_FLAGS=(-O3 -march=native)
TEST_FLAGS=(-O2)

"$CXX_BIN" "${TEST_FLAGS[@]}" "${COMMON_FLAGS[@]}" \
  "$ROOT_DIR/tests/test_stable_partition.cpp" \
  -o "$BUILD_DIR/test_stable_partition"

"$CXX_BIN" "${RELEASE_FLAGS[@]}" "${COMMON_FLAGS[@]}" \
  "$ROOT_DIR/benchmarks/bench_stable_partition.cpp" \
  -o "$BUILD_DIR/bench_stable_partition"

"$CXX_BIN" "${TEST_FLAGS[@]}" "${COMMON_FLAGS[@]}" \
  "$ROOT_DIR/examples/quickstart.cpp" \
  -o "$BUILD_DIR/quickstart"

echo "Build complete: $BUILD_DIR"
