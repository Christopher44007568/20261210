#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="$ROOT_DIR/build"
mkdir -p "$BUILD_DIR"

if [[ -n "${CXX:-}" ]]; then
    CXX_BIN="$CXX"
else
    CXX_BIN=""
    for candidate in g++ clang++ /home/hj/.local/bin/g++; do
        if command -v "$candidate" >/dev/null 2>&1; then
            CXX_BIN="$(command -v "$candidate")"
            break
        fi
    done
fi

if [[ -z "$CXX_BIN" || ! -x "$CXX_BIN" ]]; then
    echo "error: no C++17 compiler found (set CXX=/path/to/g++ or clang++)" >&2
    exit 1
fi

CXX_STD="${CXX_STD:-c++17}"
OPT_FLAGS="${OPT_FLAGS:--O3}"
NATIVE_FLAGS="${NATIVE_FLAGS:--march=native}"
WARNING_FLAGS="-Wall -Wextra -Wpedantic"
NUMERIC_FLAGS="-fno-fast-math"
THREAD_FLAGS="-pthread"
OPENMP_FLAGS="-fopenmp"

EXTRA_LDFLAGS=()
if [[ -d /home/hj/.local/lz4-gcc-lib ]]; then
    EXTRA_LDFLAGS+=(-L/home/hj/.local/lz4-gcc-lib)
fi

echo "Using C++ compiler: $CXX_BIN"

"$CXX_BIN" -std="$CXX_STD" $OPT_FLAGS $NATIVE_FLAGS $WARNING_FLAGS \
    "$OPENMP_FLAGS" "$THREAD_FLAGS" "$NUMERIC_FLAGS" \
    -I"$ROOT_DIR/include" "${EXTRA_LDFLAGS[@]}" \
    "$ROOT_DIR/tests/test_segmented_scan.cpp" "$ROOT_DIR/src/c_api.cpp" \
    -o "$BUILD_DIR/test_segmented_scan"

"$CXX_BIN" -std="$CXX_STD" $OPT_FLAGS $NATIVE_FLAGS $WARNING_FLAGS \
    "$OPENMP_FLAGS" "$THREAD_FLAGS" "$NUMERIC_FLAGS" \
    -I"$ROOT_DIR/include" "${EXTRA_LDFLAGS[@]}" \
    "$ROOT_DIR/benchmarks/bench_segmented_scan.cpp" \
    -o "$BUILD_DIR/bench_segmented_scan"

"$CXX_BIN" -std="$CXX_STD" $OPT_FLAGS $NATIVE_FLAGS $WARNING_FLAGS \
    "$THREAD_FLAGS" "$NUMERIC_FLAGS" -fPIC \
    -I"$ROOT_DIR/include" "${EXTRA_LDFLAGS[@]}" \
    -shared "$ROOT_DIR/src/c_api.cpp" \
    -o "$BUILD_DIR/libsegmented_scan.so"

echo "Build complete:"
echo "  $BUILD_DIR/test_segmented_scan"
echo "  $BUILD_DIR/bench_segmented_scan"
echo "  $BUILD_DIR/libsegmented_scan.so"
