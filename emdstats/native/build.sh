#!/usr/bin/env bash
# Build the optional C accelerator for emdstats.  The package works without it
# (pure-Python engine); this only raises the merge/sweep throughput ceiling.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CC="${CC:-cc}"

if ! command -v "$CC" >/dev/null 2>&1; then
    echo "emdstats native build: compiler '$CC' not found; using pure-Python engine" >&2
    exit 0
fi

"$CC" -O3 -std=c11 -shared -fPIC -Wall -Wextra \
    -o "$HERE/libemdnative.so" "$HERE/emd_native.c" -lm
echo "built $HERE/libemdnative.so"
