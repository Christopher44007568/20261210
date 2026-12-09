#!/usr/bin/env bash
# Full local validation: unit tests + independent acceptance gates.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== build optional native accelerator (best effort) =="
bash emdstats/native/build.sh || echo "native build skipped; pure-Python engine will be used"

echo "== unit tests =="
python3 tests/test_emdstats.py

echo "== acceptance audit =="
python3 acceptance.py

echo "== orchestrated report =="
python3 run_all_tests.py
