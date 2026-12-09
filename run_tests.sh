#!/usr/bin/env bash
# Run the unittest suite and the full acceptance gate.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
python3 -m unittest discover -s tests -v
exec python3 acceptance.py "$@"
