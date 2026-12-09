#!/usr/bin/env bash
# Run the full acceptance gates (exit code mirrors pass/fail).
set -euo pipefail
cd "$(dirname "$0")"
python3 -m stochround.acceptance "$@"
