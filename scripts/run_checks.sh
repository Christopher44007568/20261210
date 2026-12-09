#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m py_compile pack_indexer/*.py benchmarks/benchmark_pack.py tests/*.py
python3 -m unittest tests.test_pack_indexer -v
python3 benchmarks/benchmark_pack.py chain --length 1000 --object-bytes 256
