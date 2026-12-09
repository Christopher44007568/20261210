#!/usr/bin/env bash
# Build the conv2d C ABI library (shared + static) and the acceptance/bench
# binaries. Zero third-party dependencies; needs only a C++17 compiler.
#
# Honors CXX and EXTRA_CXXFLAGS from the environment.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="$ROOT/build"
mkdir -p "$BUILD_DIR"

if [[ -z "${CXX:-}" ]]; then
    if command -v g++ >/dev/null 2>&1 && \
       echo 'int main(){}' | g++ -x c++ - -o /tmp/.conv2d_probe 2>/dev/null; then
        CXX=g++
    elif command -v clang++ >/dev/null 2>&1; then
        CXX=clang++
    else
        echo "error: no working C++17 compiler found" >&2
        exit 1
    fi
fi

CXXFLAGS=(
    -O3
    -std=c++17
    -pthread
    -Wall
    -Wextra
    -Wno-unused-parameter
)
if [[ "${CONV2D_WERROR:-0}" == "1" ]]; then
    CXXFLAGS+=(-Werror)
fi

echo "Using compiler: $($CXX --version 2>/dev/null | head -1)"

INCLUDES=(-I"$ROOT/include" -I"$ROOT/src")
EXTRA=(${EXTRA_CXXFLAGS:-})

compile() {  # src out extra-flags...
    local src="$1"; local out="$2"; shift 2
    echo "  CC $(basename "$src") -> $(basename "$out") $*"
    "$CXX" "${CXXFLAGS[@]}" -fPIC "${INCLUDES[@]}" "$@" ${EXTRA[@]} \
        -c "$src" -o "$out"
}

CORE_OBJ="$BUILD_DIR/conv2d.o"
AVX2_OBJ="$BUILD_DIR/kernel_avx2.o"
AVX512_OBJ="$BUILD_DIR/kernel_avx512.o"
ACCEPT_OBJ="$BUILD_DIR/acceptance.o"
BENCH_OBJ="$BUILD_DIR/bench.o"

compile "$ROOT/src/conv2d.cpp" "$CORE_OBJ"
compile "$ROOT/src/kernel_avx2.cpp" "$AVX2_OBJ" -mavx2 -mfma
compile "$ROOT/src/kernel_avx512.cpp" "$AVX512_OBJ" -mavx512f -mavx512dq -mfma
compile "$ROOT/tests/acceptance.cpp" "$ACCEPT_OBJ"
compile "$ROOT/tests/bench.cpp" "$BENCH_OBJ"

CORE_OBJECTS=("$CORE_OBJ" "$AVX2_OBJ" "$AVX512_OBJ")

# Shared library for ctypes / external C++ harnesses.
"$CXX" "${CXXFLAGS[@]}" -shared -fPIC "${CORE_OBJECTS[@]}" \
    -o "$BUILD_DIR/libconv2d.so"

# Static library for the in-repo binaries and C++ consumers.
ar rcs "$BUILD_DIR/libconv2d.a" "${CORE_OBJECTS[@]}"

"$CXX" "${CXXFLAGS[@]}" "$ACCEPT_OBJ" "$BUILD_DIR/libconv2d.a" \
    -o "$BUILD_DIR/conv2d_acceptance"

"$CXX" "${CXXFLAGS[@]}" "$BENCH_OBJ" "$BUILD_DIR/libconv2d.a" \
    -o "$BUILD_DIR/conv2d_bench"

echo "Built:"
echo "  $BUILD_DIR/libconv2d.so"
echo "  $BUILD_DIR/libconv2d.a"
echo "  $BUILD_DIR/conv2d_acceptance"
echo "  $BUILD_DIR/conv2d_bench"
