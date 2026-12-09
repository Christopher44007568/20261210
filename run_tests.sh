#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

make -j"$(nproc)" all
mkdir -p artifacts
./build/test_mask_attention 2>&1 | tee artifacts/unit-test.log
python3 tools/acceptance.py
