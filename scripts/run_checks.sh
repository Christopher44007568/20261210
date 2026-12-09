#!/usr/bin/env bash
# One-command check: build, unit tests and full acceptance gates.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 run_all_tests.py
