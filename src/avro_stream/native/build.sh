#!/usr/bin/env bash
# Build the optional native acceleration shared object.
# The reader works without it; this only raises throughput.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CC="${CC:-cc}"
if ! command -v "$CC" >/dev/null 2>&1; then
    CC=gcc
fi

"$CC" -O3 -fvisibility=hidden -fPIC -shared \
    "$HERE/avro_native.c" -o "$HERE/libavro_native.so"
echo "built $HERE/libavro_native.so"
