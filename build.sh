#!/usr/bin/env bash
# Builds the fused normalization+activation shared library.
#
# Honors CXX / EXTRA_CXXFLAGS from the environment. On hosts where the system
# compiler lacks a C++ backend it falls back to the local extracted toolchain
# wrapper at ~/toolchain/usr/bin/g++-wrapper.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="$ROOT/build"
mkdir -p "$BUILD_DIR"

if [[ -z "${CXX:-}" ]]; then
    # Prefer the known-good local wrapper when present: some PATH-provided g++
    # wrappers link a static libgomp that cannot be used in a shared object.
    if [[ -x "$HOME/toolchain/usr/bin/g++-wrapper" ]]; then
        CXX="$HOME/toolchain/usr/bin/g++-wrapper"
    elif command -v g++ >/dev/null 2>&1 && echo 'int main(){}' | g++ -x c++ - -o /tmp/.fna_probe 2>/dev/null; then
        CXX=g++
    else
        echo "error: no working C++ compiler found" >&2
        exit 1
    fi
fi

# -march=native is intentionally omitted for portable wheels; -O3 vectorizes
# the Welford lanes without -ffast-math, so floating-point associativity
# guarantees (and thus deterministic, reference-matching results) are kept.
CXXFLAGS=(
    -O3
    -std=c++17
    -fPIC
    -fopenmp
    -fvisibility=hidden
    -Wall
    -Wextra
    -Werror
)

OUT="$BUILD_DIR/libfused_norm_act.so"
echo "Using compiler: $CXX"
"$CXX" "${CXXFLAGS[@]}" ${EXTRA_CXXFLAGS:-} \
    "$ROOT/src/fused_norm_act_kernel.cpp" \
    -shared -o "$OUT"

echo "Built $OUT"
