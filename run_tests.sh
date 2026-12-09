#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ ! -f src/mqtt5_publish/native/libmqtt5_fast.so ]] && command -v cc >/dev/null 2>&1; then
  bash native/build_native.sh
fi
PYTHONPATH=src python3 run_all_tests.py
