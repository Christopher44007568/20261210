#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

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

"$GO_BIN" test -run '^$' -bench 'BenchmarkBulkThroughput|BenchmarkRichEventStream' -benchtime=1s -benchmem .
