#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts

if command -v go >/dev/null 2>&1; then
  GO_BIN="go"
elif [[ -x /home/hj/go/bin/go ]]; then
  GO_BIN="/home/hj/go/bin/go"
else
  echo "Go 1.23+ is required" >&2
  exit 127
fi

export GOTOOLCHAIN=local

"$GO_BIN" test . \
  -run '^$' \
  -bench 'Benchmark(Base6464KiBChunks|QuotedPrintable64KiBChunks)' \
  -benchtime=2s -count=1 -benchmem \
  2>&1 | tee artifacts/benchmark-go.txt

"$GO_BIN" build -o /tmp/mimeflow-bench ./cmd/mimeflow
/tmp/mimeflow-bench bench --bytes 268435456 --encoding base64 2>&1 | tee artifacts/benchmark-cli-base64.txt
/tmp/mimeflow-bench bench --bytes 268435456 --encoding quoted-printable 2>&1 | tee artifacts/benchmark-cli-qp.txt
