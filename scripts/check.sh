#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

make native
python3 -m unittest discover -s tests -v
python3 benchmarks/benchmark.py --json artifacts/benchmark-report.json
python3 acceptance.py --from-benchmark artifacts/benchmark-report.json --skip-unit
