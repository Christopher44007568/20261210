#!/usr/bin/env bash
# Builds the editbatch C++ core as a position-independent shared library that
# the Python package loads through ctypes (no Python development headers or
# third-party Python packages required).
#
# Honors CXX and EXTRA_CXXFLAGS from the environment.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="$ROOT/build"
mkdir -p "$BUILD_DIR"

if [[ -z "${CXX:-}" ]]; then
    if command -v g++ >/dev/null 2>&1 && \
       echo 'int main(){}' | g++ -x c++ - -o /tmp/.editbatch_probe 2>/dev/null; then
        CXX=g++
    elif command -v clang++ >/dev/null 2>&1; then
        CXX=clang++
    else
        echo "error: no working C++ compiler (g++/clang++) found" >&2
        exit 1
    fi
fi

OUT="$BUILD_DIR/libeditbatch.so"
echo "Using compiler: $CXX"
"$CXX" \
    -std=c++17 -O3 -pipe \
    -fPIC -fvisibility=hidden \
    -Wall -Wextra -Wshadow -Wconversion \
    -pthread \
    ${EXTRA_CXXFLAGS:-} \
    "$ROOT/src/edit_batch.cpp" \
    -shared -o "$OUT"

echo "Built $OUT"
