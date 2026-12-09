#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m compileall -q grpc_web_framer tests benchmarks examples
python3 -m unittest discover -s tests -v
python3 benchmarks/bench_throughput.py \
  --total-mb 32 \
  --message-size 16384 \
  --chunk-size 4096 \
  --verify \
  --require-mb-s 300
