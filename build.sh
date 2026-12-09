#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="$ROOT/build"
NATIVE_DIR="$ROOT/ksdiff/native"
mkdir -p "$BUILD_DIR" "$NATIVE_DIR"

CXX="${CXX:-g++}"
if ! command -v "$CXX" >/dev/null 2>&1; then
    CXX="c++"
fi

LIB_NAME="libksdiff.so"
OUT="$BUILD_DIR/$LIB_NAME"

"$CXX" -O3 -std=gnu++17 -fPIC -fvisibility=hidden \
    -Wall -Wextra -Wshadow \
    "$ROOT/src/ks_diff.cpp" \
    -shared -o "$OUT"

cp "$OUT" "$NATIVE_DIR/$LIB_NAME"
echo "built $OUT"
echo "copied $NATIVE_DIR/$LIB_NAME"
