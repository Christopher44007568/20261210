#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

make lib example >/dev/null
mkdir -p artifacts

{
    echo "# crc32c-stream memory report"
    echo "generated_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo
    echo "## runtime state"
    ./build/stream_example
    echo "CRC32C_CHECKPOINT_SIZE=$(grep -E '#define CRC32C_CHECKPOINT_SIZE' include/crc32c_stream.h | awk '{print $3}')"
    echo "library_core_heap_calls=$(grep -cE '\b(malloc|calloc|realloc|free)[[:space:]]*\(' src/crc32c.c include/crc32c_stream.h || true)"
    echo
    echo "## core object sections (bytes)"
    size build/crc32c.o
    echo
    echo "## read-only lookup table symbol"
    nm -S build/crc32c.o | grep ' CRC32C_TABLE$'
    echo
    echo "## CLI binary sections (includes libc and argument handling)"
    size build/crc32c
    echo
    echo "## shared library file"
    ls -l build/libcrc32c_stream.so.1.0.0
} | tee artifacts/memory-report.txt
