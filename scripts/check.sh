#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

./run_tests.sh

GO_BIN="${GO:-}"
if [[ -z "$GO_BIN" ]]; then
  if command -v go >/dev/null 2>&1; then
    GO_BIN="go"
  elif [[ -x /home/hj/go/bin/go ]]; then
    GO_BIN="/home/hj/go/bin/go"
  else
    echo "go toolchain not found" >&2
    exit 127
  fi
fi

mkdir -p artifacts
echo "== acceptance benchmark =="
"$GO_BIN" run ./cmd/thriftbench \
  -verify \
  -workload bulk \
  -bytes 67108864 \
  -block 32768 \
  -runs 3 \
  -out artifacts/benchmark-report.json

echo "checks passed; report: artifacts/benchmark-report.json"
