#!/usr/bin/env bash
# Build the optional C++/long-double acceleration core.
# The prebuilt library is shipped in paircorr/native/; this script rebuilds it
# from source (g++ >= 10 with C++17 is required).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/paircorr/native/paircorr_core.cpp"
OUT="$ROOT/paircorr/native/libpaircorr.so"

if ! command -v g++ >/dev/null 2>&1; then
  echo "g++ not found; the package will use its pure-Python backend." >&2
  exit 0
fi

g++ -O3 -std=c++17 -Wall -Wextra -shared -fPIC \
  "$SRC" -o "$OUT"
echo "built $OUT"
