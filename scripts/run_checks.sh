#!/usr/bin/env bash
# Full local verification: unit tests, acceptance gates, benchmark report.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== unit tests =="
python3 -m unittest discover -s tests

echo "== acceptance gates =="
python3 acceptance.py

echo "== benchmark =="
python3 -m psi benchmark --json artifacts/benchmark-report.json

echo "All checks completed; reports in artifacts/"
